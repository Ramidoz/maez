"""Daemon-owned Workshop processes. No guest state or log files on the host.

Each watcher owns its Popen from spawn through wait. Linux parent-death signals
follow the *launching thread*. The bwrap monitor stays alive to reap its PID 1
even when a grandchild starts another session.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import fcntl
import json
import logging
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
import time
import uuid

from core.plastic.host_body import cpu_pool_cores, living_slots
from core.self_dev import workshop_runtime as wr, workshop_scope
from core.self_dev.workshop_scope import scope_command

MAX_LIVING_PROCESSES = living_slots()
MAX_RECENT = 8
logger = logging.getLogger("maez.workshop")


def _body_gauge(count: int) -> None:
    """Tell the continuous body how many Workshop jobs are in flight, if it runs."""
    try:
        organ = sys.modules.get("core.plastic.placenta_live_body")
        if organ is not None:
            organ.set_slot_active_count(organ.SLOT_WORKSHOP, count)
    except Exception:
        pass


@dataclass
class _Job:
    key: str = field(default_factory=lambda: "proc-" + uuid.uuid4().hex[:16])
    ready: threading.Event = field(default_factory=threading.Event)
    stop: threading.Event = field(default_factory=threading.Event)
    watcher: threading.Thread | None = None
    status: str = "starting"
    returncode: int | None = None
    error: str = ""
    tail: bytearray = field(default_factory=bytearray)
    total: int = 0
    pending: int = 0
    lines: int = 0
    web_tainted: bool = False
    surfaced: bool = False
    monitor_pid: int = 0
    applied_pct: float | None = None
    started_mono: float | None = None
    finished_mono: float | None = None

    def info(self, *, shared: bool) -> dict:
        return dict(
            web_tainted=self.web_tainted or (shared and self.status in ("starting", "running")),
            process_id=self.key,
            status=self.status,
            returncode=self.returncode,
            bytes=self.total,
            truncated=self.total > len(self.tail),
        )


def _namespace_handle(proc: subprocess.Popen, report: bytes) -> int | None:
    """Pin the bwrap namespace reaper, never a guest-provided or saved PID."""
    if not report:
        raise wr.WorkshopError("sandbox startup failed")
    info = json.loads(report)
    child = int(info["child-pid"])
    try:
        fd = os.pidfd_open(child)
    except ProcessLookupError:
        return None  # Already reaped by bwrap.
    try:
        status = Path(f"/proc/{child}/status").read_text()
        if (
            f"PPid:\t{proc.pid}\n" not in status
            or int(status.split("NSpid:")[1].splitlines()[0].split()[-1]) != 1
        ):
            raise wr.WorkshopError("unverified sandbox PID namespace")
        return fd
    except FileNotFoundError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise


def _terminate(proc: subprocess.Popen, handle: int | None) -> None:
    if proc.poll() is not None:
        return
    if handle is not None:
        try:
            signal.pidfd_send_signal(handle, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=2)
            return
        except subprocess.TimeoutExpired:
            pass
    # Only for failed handshakes / broken monitors. No competing thread reaps.
    wr._kill_proc_group(proc)
    proc.wait()


class LivingWorkshop:
    """One process table per daemon. A host lock prevents a second writer."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active: dict[str, _Job] = {}
        self._recent: deque[_Job] = deque()
        self._events: deque[tuple[str, int, int]] = deque(maxlen=64)
        self._root: Path | None = None
        self._lease: int | None = None
        self._closed = False
        self._crashes = 0
        self._budget: float | None = None
        self._quota_changed = threading.Event()
        self._quota_thread: threading.Thread | None = None

    def apply_cpu_quota_pct(self, pct: float) -> None:
        """Submit a shared CPU budget. No service calls or waits on the caller."""
        capacity = 100 * cpu_pool_cores()
        if not 0.05 * capacity <= pct <= capacity:
            raise ValueError("Workshop CPU request outside available pool")
        with self._lock:
            self._budget = pct
            self._schedule_quota_locked()

    def _schedule_quota_locked(self):
        if self._closed or self._budget is None or not self._active:
            return
        self._quota_changed.set()
        if self._quota_thread is None or not self._quota_thread.is_alive():
            self._quota_thread = threading.Thread(
                target=self._quota_loop, daemon=True, name="maez-workshop-quota"
            )
            self._quota_thread.start()

    def _running_locked(self):
        return [j for j in self._active.values() if j.status == "running"]

    def regulation_snapshot(self):
        with self._lock:
            jobs = self._running_locked()
            count = len(jobs)
            verified = bool(
                count
                and self._budget is not None
                and all(
                    job.applied_pct is not None
                    and abs(job.applied_pct - self._budget / count) < 0.1
                    for job in jobs
                )
            )
            return dict(active_jobs=count, crashes=self._crashes, quota_applied=verified)

    def _quota_loop(self):
        """Coalesce requests and report verified cpu.max separately from the target."""
        while self._quota_changed.wait():
            with self._lock:
                if self._closed:
                    return
                self._quota_changed.clear()
                jobs = self._running_locked()
                pct = self._budget / max(1, len(jobs))
            for job in jobs:
                if self._quota_changed.is_set():
                    break
                if job.stop.is_set() or (
                    job.applied_pct is not None and abs(job.applied_pct - pct) < 0.1
                ):
                    continue
                unit = f"maez-workshop-{job.key}.scope"
                actual = None
                try:
                    leaf = workshop_scope.scope_leaf(unit, job.monitor_pid)
                    workshop_scope.set_cpu_quota(unit, pct)
                    quota, period = map(int, (leaf / "cpu.max").read_text().split())
                    if 0 < quota <= period * cpu_pool_cores():
                        actual = 100 * quota / period
                except (OSError, ValueError, subprocess.SubprocessError):
                    logger.debug("Workshop quota unavailable for %s", job.key)
                with self._lock:
                    if self._active.get(job.key) is job:
                        job.applied_pct = actual

    def presence_jobs(self) -> list[dict] | None:
        """No workspace traversal, taint reads, output, or desk acknowledgement."""
        if not self._lock.acquire(blocking=False):
            return None  # Contention is not evidence of an empty garden.
        try:
            now = time.monotonic()
            return [
                dict(process_id=j.key, status=j.status, bytes=j.total,
                     elapsed_s=round((j.finished_mono or now) - j.started_mono, 1)
                     if j.started_mono is not None else None)
                for j in (*self._active.values(), *self._recent)
            ]
        finally:
            self._lock.release()

    def snapshot(self, root: Path, *, desk: bool = False) -> list[dict]:
        """Passive desk view. Never creates a directory or starts a worker."""
        with self._lock:
            if self._root != root:
                return []
            shared = wr.shared_taint(root)
            return [
                job.info(shared=shared)
                for job in (*self._active.values(), *self._recent)
                if not desk or not job.surfaced
            ]

    def mark_surfaced(self, ids: set[str]) -> None:
        with self._lock:
            for job in self._recent:
                if job.key in ids:
                    job.surfaced = True

    def has_activity(self, root: Path) -> bool:
        with self._lock:
            return self._root == root and bool(self._active or self._events)

    def drain(self, root: Path) -> tuple[bool, list[tuple[str, int, int]]]:
        """One numeric output delta per active job per bus poll. No text or IDs."""
        with self._lock:
            if self._root != root:
                return False, []
            for job in self._active.values():
                self._flush_delta(job)
            batch = list(self._events)
            self._events.clear()
            return bool(self._active) or bool(batch), batch

    def _flush_delta(self, job: _Job) -> None:
        if job.pending:
            self._events.append(("output", job.pending, job.lines))
            job.pending = job.lines = 0

    def dispatch(
        self,
        root: Path,
        action: str,
        *,
        process_id: str = "",
        argv: list[str] | None = None,
        web_tainted: bool = False,
    ) -> dict:
        if action not in ("start", "stop", "list", "tail"):
            raise wr.WorkshopError("expected start, list, tail or stop")
        if action == "stop" and web_tainted:
            raise wr.WorkshopError("Refused: web-tainted turns cannot stop Workshop processes")
        root = wr._ensure_root(root)
        if action == "list":
            rows = self.snapshot(root)
            # Per-job flags describe a future tail. No output is returned here.
            return {"web_tainted": False, "processes": rows}
        if action == "start":
            if (
                process_id
                or not isinstance(argv, list)
                or not argv
                or not all(isinstance(a, str) and "\0" not in a for a in argv)
                or not argv[0].strip()
                or len(argv) > 256
                or sum(len(a.encode()) for a in argv) > wr.MAX_CAPTURE_BYTES
            ):
                raise wr.WorkshopError("start requires a nonempty bounded argv array")
            job = self._start(root, argv, web_tainted)
        else:
            with self._lock:
                job = next(
                    (
                        j
                        for j in (*self._active.values(), *self._recent)
                        if j.key == process_id and self._root == root
                    ),
                    None,
                )
            if job is None or argv is not None:
                raise wr.WorkshopError("expected a known Workshop process_id")
            if action == "stop":
                job.stop.set()
                job.watcher.join(timeout=5.0)
                if job.watcher.is_alive():
                    raise wr.WorkshopError("Workshop stop timed out, cleanup still pending")
        with self._lock:
            info = job.info(shared=wr.shared_taint(root))
            if action == "tail":
                info["tail"] = bytes(job.tail).decode("utf-8", errors="replace")
        return info

    def _start(self, root: Path, argv: list[str], web_tainted: bool) -> _Job:
        if not os.access("/usr/bin/systemd-run", os.X_OK):
            raise wr.WorkshopError("living sandbox requires systemd-run")
        body = wr._execution_budget(root)
        command = wr._build_bwrap_argv(root=root, inner_argv=argv, timeout_s=None, body=body)
        job = _Job()
        job.watcher = threading.Thread(
            target=self._watch, args=(job, root, command, body), name=job.key, daemon=True
        )
        with self._lock:
            if self._closed or self._root not in (None, root):
                raise wr.WorkshopError("workshop unavailable")
            if len(self._active) >= MAX_LIVING_PROCESSES:
                raise wr.WorkshopError("no free Workshop process slot")
            if self._lease is None:
                fd = os.open(wr._living_lock(root), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    os.close(fd)
                    raise wr.WorkshopError("another supervisor owns this Workshop") from exc
                self._lease, self._root = fd, root
            self._active[job.key] = job
            _body_gauge(len(self._active))
            try:
                wr.taint_before_execution(root, web_tainted)
                job.watcher.start()
            except BaseException:
                self._release(job)
                raise
        if not job.ready.wait(timeout=10.0):
            job.stop.set()
            job.watcher.join(timeout=5.0)
            raise wr.WorkshopError("sandbox startup timed out")
        if job.error:
            raise wr.WorkshopError(job.error)
        return job

    def _release(self, job: _Job) -> None:
        self._active.pop(job.key)
        _body_gauge(len(self._active))
        self._schedule_quota_locked()
        if not self._active and self._lease is not None:
            os.close(self._lease)
            self._lease = None

    def _capture(self, job: _Job, stream) -> bool:
        try:
            data = os.read(stream.fileno(), wr.MAX_CAPTURE_BYTES)
        except BlockingIOError:
            return True
        if not data:
            return False
        with self._lock:
            job.tail.extend(data)
            del job.tail[: -wr.MAX_CAPTURE_BYTES]
            job.total += len(data)
            job.pending += len(data)
            job.lines += data.count(b"\n")
        return True

    def _watch(self, job: _Job, root: Path, command: list[str], body) -> None:
        status = "crashed"
        proc = handle = None
        try:
            rd, wd = os.pipe()
            with os.fdopen(rd, "rb") as report:
                try:
                    proc = subprocess.Popen(
                        scope_command(
                            job.key, [command[0], "--json-status-fd", str(wd), *command[1:]],
                            root=root, body=body,
                        ),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        env={"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
                        cwd="/",
                        close_fds=True,
                        pass_fds=(wd,),
                        start_new_session=True,
                    )
                finally:
                    os.close(wd)
                poller = select.poll()
                poller.register(report, select.POLLIN)
                while not poller.poll(50):
                    if job.stop.is_set():
                        raise wr.WorkshopError("cancelled during startup")
                handle = _namespace_handle(proc, report.readline(4096))
                poller.unregister(report)
                poller.register(proc.stdout, select.POLLIN)
                os.set_blocking(proc.stdout.fileno(), False)
                with self._lock:
                    job.status = "running"
                    job.started_mono = time.monotonic()
                    job.monitor_pid = proc.pid
                    self._schedule_quota_locked()
                    self._events.append(("running", 0, 0))
                job.ready.set()
                opened = True
                next_check = 0.0
                while proc.poll() is None:
                    if job.stop.is_set():
                        status = "stopped"
                        _terminate(proc, handle)
                        break
                    now = time.monotonic()
                    if now >= next_check:
                        try:
                            wr._disk_budget(root)
                        except wr.WorkshopError:
                            status = "quota_exceeded"
                            _terminate(proc, handle)
                            break
                        next_check = now + wr._POLL_INTERVAL
                    if not opened:
                        job.stop.wait(0.05)
                    elif poller.poll(50):
                        opened = self._capture(job, proc.stdout)
                while opened and self._capture(job, proc.stdout):
                    pass
                if proc.returncode == 0 and status == "crashed":
                    try:
                        wr._disk_budget(root)
                    except wr.WorkshopError:
                        status = "quota_exceeded"
                    else:
                        status = "exited"
        except Exception as exc:
            if not job.ready.is_set():
                job.error = f"sandbox startup failed ({type(exc).__name__})"
            logger.warning("Workshop watcher failed for %s (%s)", job.key, type(exc).__name__)
        finally:
            if proc is not None:
                _terminate(proc, handle)
                proc.stdout.close()
            if handle is not None:
                os.close(handle)
            with self._lock:
                self._flush_delta(job)
                job.status = status
                job.finished_mono = time.monotonic()
                job.returncode = proc.returncode if proc else None
                job.web_tainted = wr.shared_taint(root)
                self._release(job)
                if not job.error:
                    if status in {"crashed", "quota_exceeded"}:
                        self._crashes += 1
                    self._events.append((status, 0, 0))
                    self._recent.appendleft(job)
                    while len(self._recent) > MAX_RECENT:
                        self._recent.pop()
                job.ready.set()

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            self._quota_changed.set()
            jobs = list(self._active.values())
            for job in jobs:
                job.stop.set()
        deadline = time.monotonic() + 5.0
        for job in jobs:
            job.watcher.join(timeout=max(0.0, deadline - time.monotonic()))
            if job.watcher.is_alive():
                logger.error("Workshop watcher still draining during shutdown: %s", job.key)
        if self._quota_thread is not None:
            self._quota_thread.join(timeout=max(0.0, deadline - time.monotonic()))


SUPERVISOR = LivingWorkshop()
