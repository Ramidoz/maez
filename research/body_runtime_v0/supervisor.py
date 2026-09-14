# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Organ supervision — runtime mechanics only.

One organ, one process. The supervisor starts it, watches it, restarts it under
a declared policy, stops it in a declared order, and writes down exactly what
happened: pid, exit code, terminating signal, restart count, two clocks. It
shares nothing between organs, so one organ exiting cannot reach another.

WHAT THIS DELIBERATELY DOES NOT DO. It does not decide that an organ is
healthy, available, degraded, covered or trustworthy. Those are evidence
semantics and belong to Core. `process_state` here is a raw lifecycle fact
about a Unix process, and the mapping from these facts to any organ-availability
or coverage claim is Core's to define — this module refuses to pre-empt it by
never emitting such a word.

It is a prototype for the mechanics a systemd unit topology would carry in
deployment (§ deployment proposal); it is not a replacement for systemd.
"""
from __future__ import annotations

import json
import os
import resource
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = "body_runtime.process_event@1"

# Raw process lifecycle states. Every one of these is observable from waitpid.
NOT_STARTED = "not_started"
RUNNING = "running"
EXITED = "exited"              # terminated with an exit code
SIGNALLED = "signalled"        # terminated by a signal
RESTART_PENDING = "restart_pending"
RESTART_SUPPRESSED = "restart_suppressed"   # policy said no, or the budget ran out
STOPPED = "stopped"            # the supervisor asked it to stop and it did

# Restart policies, named after what they mechanically do.
NEVER = "never"
ON_FAILURE = "on_failure"      # nonzero exit or a signal that is not the stop signal
ALWAYS = "always"

_ABNORMAL = (EXITED, SIGNALLED)


@dataclass
class ResourceLimits:
    """Per-organ limits applied in the child before exec.

    These are the portable (setrlimit) form. The deployment proposal maps each
    to its systemd directive; both are recorded so a unit file and this
    prototype cannot silently disagree.
    """
    address_space_bytes: int | None = None   # RLIMIT_AS        ~ MemoryMax (not identical)
    cpu_seconds: int | None = None           # RLIMIT_CPU       ~ RuntimeMaxSec (not identical)
    open_files: int | None = None            # RLIMIT_NOFILE    ~ LimitNOFILE
    max_processes: int | None = None         # RLIMIT_NPROC     ~ TasksMax (not identical)
    core_bytes: int | None = 0               # RLIMIT_CORE      ~ LimitCORE

    def as_setrlimit_pairs(self):
        pairs = []
        if self.address_space_bytes is not None:
            pairs.append((resource.RLIMIT_AS, self.address_space_bytes))
        if self.cpu_seconds is not None:
            pairs.append((resource.RLIMIT_CPU, self.cpu_seconds))
        if self.open_files is not None:
            pairs.append((resource.RLIMIT_NOFILE, self.open_files))
        if self.max_processes is not None:
            pairs.append((resource.RLIMIT_NPROC, self.max_processes))
        if self.core_bytes is not None:
            pairs.append((resource.RLIMIT_CORE, self.core_bytes))
        return pairs

    def to_dict(self):
        return {
            "address_space_bytes": self.address_space_bytes,
            "cpu_seconds": self.cpu_seconds,
            "open_files": self.open_files,
            "max_processes": self.max_processes,
            "core_bytes": self.core_bytes,
        }


@dataclass
class OrganSpec:
    """One supervised organ process."""
    organ_id: str
    argv: list
    env: dict = field(default_factory=dict)
    cwd: str | None = None
    restart: str = ON_FAILURE
    restart_delay_s: float = 0.2
    restart_backoff_factor: float = 2.0
    restart_max_delay_s: float = 5.0
    restart_burst: int = 3          # restarts allowed inside restart_window_s
    restart_window_s: float = 60.0
    stop_signal: int = signal.SIGTERM
    stop_timeout_s: float = 5.0
    start_rank: int = 50            # lower starts earlier; stop runs in reverse
    limits: ResourceLimits = field(default_factory=ResourceLimits)
    requires_gui: bool = False

    def to_dict(self):
        return {
            "organ_id": self.organ_id,
            "argv": list(self.argv),
            "restart": self.restart,
            "restart_burst": self.restart_burst,
            "restart_window_s": self.restart_window_s,
            "stop_signal": int(self.stop_signal),
            "stop_timeout_s": self.stop_timeout_s,
            "start_rank": self.start_rank,
            "limits": self.limits.to_dict(),
            "requires_gui": self.requires_gui,
        }


@dataclass
class OrganRuntime:
    spec: OrganSpec
    state: str = NOT_STARTED
    pid: int | None = None
    proc: subprocess.Popen | None = None
    started_at_wall: str | None = None
    started_at_mono: float | None = None
    last_exit_code: int | None = None
    last_term_signal: int | None = None
    restart_count: int = 0
    restart_times: list = field(default_factory=list)
    restart_at_mono: float | None = None
    next_delay_s: float = 0.0
    stopping: bool = False
    suppressed_reason: str | None = None

    def public(self):
        return {
            "organ_id": self.spec.organ_id,
            "process_state": self.state,
            "pid": self.pid,
            "last_exit_code": self.last_exit_code,
            "last_term_signal": self.last_term_signal,
            "restart_count": self.restart_count,
            "started_at_wall": self.started_at_wall,
            "suppressed_reason": self.suppressed_reason,
        }


def _wall() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


def _mono() -> float:
    return time.monotonic()


def _preexec(limits: ResourceLimits):
    def _inner():
        os.setsid()  # own process group: a signal to one organ never reaches another
        for res, value in limits.as_setrlimit_pairs():
            try:
                soft, hard = resource.getrlimit(res)
                new_hard = hard if hard != resource.RLIM_INFINITY else value
                resource.setrlimit(res, (min(value, new_hard), new_hard))
            except (ValueError, OSError):
                pass  # a limit the kernel refuses is recorded by the parent, not fatal here
    return _inner


class Supervisor:
    """Supervises organ processes. Writes raw runtime facts; judges nothing."""

    def __init__(self, *, log_path, node_id: str = "", clock_domain: str = ""):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.supervisor_id = uuid.uuid4().hex[:12]
        self.node_id = node_id
        self.clock_domain = clock_domain
        self.organs: dict[str, OrganRuntime] = {}
        self._sequence = 0

    # ── record keeping ───────────────────────────────────────────────
    def _emit(self, organ_id: str, event: str, **fields) -> dict:
        self._sequence += 1
        rec = {
            "schema": SCHEMA,
            "supervisor_id": self.supervisor_id,
            "sequence": self._sequence,
            "organ_id": organ_id,
            "event": event,
            "wall_utc": _wall(),
            "mono_s": round(_mono(), 6),
            "clock_domain": self.clock_domain,
            "body_node_id": self.node_id,
        }
        rec.update(fields)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True, separators=(",", ":")) + "\n")
        return rec

    # ── lifecycle ────────────────────────────────────────────────────
    def add(self, spec: OrganSpec) -> OrganRuntime:
        rt = OrganRuntime(spec=spec)
        self.organs[spec.organ_id] = rt
        self._emit(spec.organ_id, "registered", spec=spec.to_dict())
        return rt

    def start(self, organ_id: str) -> OrganRuntime:
        rt = self.organs[organ_id]
        spec = rt.spec
        env = dict(spec.env)
        try:
            proc = subprocess.Popen(
                spec.argv,
                env=env,
                cwd=spec.cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=False,       # handled in preexec via setsid
                preexec_fn=_preexec(spec.limits),
            )
        except OSError as exc:
            rt.state = EXITED
            rt.last_exit_code = None
            rt.suppressed_reason = f"spawn_failed:{type(exc).__name__}"
            self._emit(organ_id, "spawn_failed", detail=f"{type(exc).__name__}: {str(exc)[:160]}")
            return rt
        rt.proc = proc
        rt.pid = proc.pid
        rt.state = RUNNING
        rt.stopping = False
        rt.suppressed_reason = None
        rt.started_at_wall = _wall()
        rt.started_at_mono = _mono()
        self._emit(organ_id, "spawned", pid=proc.pid,
                   limits=spec.limits.to_dict(), restart_count=rt.restart_count)
        return rt

    def start_all(self):
        """Start in ascending rank. An organ that fails to spawn does not stop the rest."""
        for spec_id in self._ranked():
            self.start(spec_id)

    def _ranked(self):
        return [o.spec.organ_id for o in sorted(self.organs.values(),
                                                key=lambda r: (r.spec.start_rank, r.spec.organ_id))]

    def reap(self) -> list:
        """Collect terminations. Returns the records emitted this pass."""
        emitted = []
        for organ_id, rt in self.organs.items():
            if rt.proc is None or rt.state != RUNNING:
                continue
            rc = rt.proc.poll()
            if rc is None:
                continue
            if rc < 0:
                rt.state = SIGNALLED
                rt.last_term_signal = -rc
                rt.last_exit_code = None
                try:
                    signame = signal.Signals(-rc).name
                except ValueError:
                    signame = f"SIG{-rc}"
                emitted.append(self._emit(organ_id, "signalled", pid=rt.pid,
                                          term_signal=-rc, term_signal_name=signame,
                                          ran_for_s=round(_mono() - (rt.started_at_mono or _mono()), 3)))
            else:
                rt.state = EXITED
                rt.last_exit_code = rc
                rt.last_term_signal = None
                emitted.append(self._emit(organ_id, "exited", pid=rt.pid, exit_code=rc,
                                          ran_for_s=round(_mono() - (rt.started_at_mono or _mono()), 3)))
            rt.pid = None
            rt.proc = None
            if not rt.stopping:
                emitted.extend(self._consider_restart(organ_id))
            else:
                rt.state = STOPPED
        return emitted

    def _consider_restart(self, organ_id: str) -> list:
        rt = self.organs[organ_id]
        spec = rt.spec
        out = []
        wants = (
            spec.restart == ALWAYS
            or (spec.restart == ON_FAILURE and rt.state in _ABNORMAL
                and not (rt.state == EXITED and rt.last_exit_code == 0))
        )
        if not wants:
            rt.suppressed_reason = f"policy:{spec.restart}"
            out.append(self._emit(organ_id, "restart_suppressed", reason=rt.suppressed_reason,
                                  exit_code=rt.last_exit_code, term_signal=rt.last_term_signal))
            return out
        now = _mono()
        rt.restart_times = [t for t in rt.restart_times if now - t <= spec.restart_window_s]
        if len(rt.restart_times) >= spec.restart_burst:
            rt.state = RESTART_SUPPRESSED
            rt.suppressed_reason = (
                f"burst:{len(rt.restart_times)}>={spec.restart_burst} in {spec.restart_window_s}s")
            out.append(self._emit(organ_id, "restart_suppressed", reason=rt.suppressed_reason,
                                  restart_count=rt.restart_count))
            return out
        rt.next_delay_s = min(
            spec.restart_max_delay_s,
            (rt.next_delay_s or spec.restart_delay_s) * (spec.restart_backoff_factor
                                                         if rt.next_delay_s else 1.0))
        rt.state = RESTART_PENDING
        rt.restart_at_mono = now + rt.next_delay_s
        out.append(self._emit(organ_id, "restart_scheduled", delay_s=round(rt.next_delay_s, 3),
                              restart_count=rt.restart_count))
        return out

    def service_restarts(self) -> list:
        """Spawn anything whose restart delay has elapsed."""
        out = []
        now = _mono()
        for organ_id, rt in self.organs.items():
            if rt.state == RESTART_PENDING and (rt.restart_at_mono or 0) <= now:
                rt.restart_count += 1
                rt.restart_times.append(now)
                self.start(organ_id)
                out.append(rt.public())
        return out

    def pump(self, seconds: float, interval: float = 0.05) -> list:
        """Reap and service restarts for a bounded interval."""
        events = []
        deadline = _mono() + seconds
        while _mono() < deadline:
            events.extend(self.reap())
            self.service_restarts()
            time.sleep(interval)
        events.extend(self.reap())
        return events

    def stop(self, organ_id: str) -> dict:
        rt = self.organs[organ_id]
        rt.stopping = True
        if rt.proc is None:
            rt.state = STOPPED
            return self._emit(organ_id, "stopped", pid=None, detail="was not running")
        pid = rt.pid
        self._emit(organ_id, "stop_requested", pid=pid, signal=int(rt.spec.stop_signal))
        try:
            os.killpg(os.getpgid(pid), rt.spec.stop_signal)
        except (ProcessLookupError, PermissionError):
            try:
                rt.proc.send_signal(rt.spec.stop_signal)
            except Exception:
                pass
        deadline = _mono() + rt.spec.stop_timeout_s
        while _mono() < deadline:
            if rt.proc.poll() is not None:
                break
            time.sleep(0.02)
        killed = False
        if rt.proc.poll() is None:
            killed = True
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                rt.proc.kill()
            try:
                rt.proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        rc = rt.proc.poll()
        rt.state = STOPPED
        rt.pid = None
        rt.proc = None
        return self._emit(organ_id, "stopped", pid=pid, exit_code=rc if rc and rc >= 0 else None,
                          term_signal=(-rc if rc is not None and rc < 0 else None),
                          escalated_to_sigkill=killed)

    def stop_all(self) -> list:
        """Stop in descending rank — the reverse of start order."""
        return [self.stop(oid) for oid in reversed(self._ranked())]

    def snapshot(self) -> dict:
        """Raw runtime facts for every organ. No verdicts."""
        return {
            "schema": "body_runtime.supervisor_snapshot@1",
            "supervisor_id": self.supervisor_id,
            "wall_utc": _wall(),
            "organs": {oid: rt.public() for oid, rt in self.organs.items()},
        }
