# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What the machine did, and when — the body's own environment sense.

BEING TOLD VERSUS SENSING

    Maez already has observations ABOUT the machine: polled snapshots
    rendered into prose for an LLM. That is being told about the world.
    A sense is different — the machine emits events, the body subscribes,
    and what is felt is the stream itself.

    These are the machine's native sensory data:

        process started · file changed · socket opened
        service stopped · device appeared · window changed

    No model belongs anywhere in this path. Unlike vision, where a
    nonsemantic encoder eventually earns a place as retina, there is
    nothing here to encode: the events are already the signal.

SUCCESS IS NOT "MAEZ KNOWS WHAT IS RUNNING"

    It is that the body can prove which events existed, when, whether any
    were dropped, and refold a contiguous interval into a topology
    WITHOUT INVENTING CONTINUITY.

    A sensory gap is an experience of missing input, not permission to
    fabricate continuity.

WHY THE REFOLD MUST BE DETERMINISTIC

    A folded topology is a claim about the log. If refolding the same log
    can produce a different state, the fold is an opinion and the log is
    decoration. The hash is what makes it a claim.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict, field

SCHEMA_VERSION = "subscribed_body.v0"

# Native event kinds. Each names a thing the machine did, never a meaning.
KIND_PROCESS_STARTED = "process_started"
KIND_PROCESS_EXITED = "process_exited"
KIND_FILE_CHANGED = "file_changed"
KIND_SOCKET_OPENED = "socket_opened"
KIND_SOCKET_CLOSED = "socket_closed"
KIND_SERVICE_STARTED = "service_started"
KIND_SERVICE_STOPPED = "service_stopped"
KIND_DEVICE_APPEARED = "device_appeared"
KIND_DEVICE_REMOVED = "device_removed"
KIND_WINDOW_CHANGED = "window_changed"

EVENT_KINDS = frozenset({
    KIND_PROCESS_STARTED, KIND_PROCESS_EXITED,
    KIND_FILE_CHANGED,
    KIND_SOCKET_OPENED, KIND_SOCKET_CLOSED,
    KIND_SERVICE_STARTED, KIND_SERVICE_STOPPED,
    KIND_DEVICE_APPEARED, KIND_DEVICE_REMOVED,
    KIND_WINDOW_CHANGED,
})

# Which kinds add and which remove, for the fold. Nothing interpretive.
_ADDS = {
    KIND_PROCESS_STARTED: "processes",
    KIND_SOCKET_OPENED: "sockets",
    KIND_SERVICE_STARTED: "services",
    KIND_DEVICE_APPEARED: "devices",
}
_REMOVES = {
    KIND_PROCESS_EXITED: "processes",
    KIND_SOCKET_CLOSED: "sockets",
    KIND_SERVICE_STOPPED: "services",
    KIND_DEVICE_REMOVED: "devices",
}


@dataclass(frozen=True)
class BodyEvent:
    segment_id: str
    event_id: str
    sequence: int
    monotonic_ns: int
    wall_clock_utc: str
    source: str
    kind: str
    subject: str
    payload_sha256: str = ""
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SubscriptionSegment:
    """One unbroken subscription. An interruption starts a NEW one."""

    segment_id: str
    opened_wall_clock_utc: str
    opened_monotonic_ns: int
    sources: tuple = ()
    open_reason: str = "start"
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def payload_hash(payload) -> str:
    return hashlib.sha256(
        json.dumps(payload or {}, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def event_identity(segment_id: str, sequence: int, payload_sha256: str) -> str:
    basis = f"{segment_id}:{int(sequence)}:{payload_sha256}"
    return "ev_" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def sequence_gaps(events) -> list[dict]:
    """Every discontinuity, stated. Segments are never joined."""
    gaps: list[dict] = []
    by_segment: dict[str, list] = {}
    for e in events or ():
        by_segment.setdefault(e.get("segment_id", ""), []).append(e)
    for segment_id, rows in by_segment.items():
        rows = sorted(rows, key=lambda r: int(r.get("sequence", 0)))
        for prev, nxt in zip(rows, rows[1:], strict=False):
            expected = int(prev.get("sequence", 0)) + 1
            actual = int(nxt.get("sequence", 0))
            if actual != expected:
                gaps.append({
                    "segment_id": segment_id,
                    "after_sequence": int(prev.get("sequence", 0)),
                    "before_sequence": actual,
                    "missing_count": actual - expected,
                })
    return gaps


def fold_topology(events, *, segment_id: str | None = None) -> dict:
    """Fold events into what exists now, and say how far the log covers it.

    Coverage is part of the state, not a footnote. A topology folded over a
    log with a hole is NOT a complete picture of the machine, and must not
    be able to present itself as one.
    """
    rows = [
        e for e in events or ()
        if segment_id is None or e.get("segment_id") == segment_id
    ]
    rows.sort(key=lambda r: (str(r.get("segment_id", "")), int(r.get("sequence", 0))))
    state: dict[str, set] = {"processes": set(), "sockets": set(),
                             "services": set(), "devices": set()}
    windows: list[str] = []
    files: dict[str, int] = {}
    applied = 0
    for e in rows:
        kind = str(e.get("kind") or "")
        subject = str(e.get("subject") or "")
        if kind in _ADDS:
            state[_ADDS[kind]].add(subject)
        elif kind in _REMOVES:
            state[_REMOVES[kind]].discard(subject)
        elif kind == KIND_WINDOW_CHANGED:
            windows.append(subject)
        elif kind == KIND_FILE_CHANGED:
            files[subject] = files.get(subject, 0) + 1
        else:
            continue
        applied += 1
    gaps = sequence_gaps(rows)
    topology = {
        "schema_version": SCHEMA_VERSION,
        "segments": sorted({str(e.get("segment_id", "")) for e in rows}),
        "processes": sorted(state["processes"]),
        "sockets": sorted(state["sockets"]),
        "services": sorted(state["services"]),
        "devices": sorted(state["devices"]),
        "focused_window": windows[-1] if windows else None,
        "window_changes": len(windows),
        "files_changed": dict(sorted(files.items())),
        "events_applied": applied,
        "coverage": "complete" if not gaps else "gapped",
        "gaps": gaps,
    }
    topology["topology_sha256"] = hashlib.sha256(
        json.dumps(topology, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return topology


def refold_matches(events, *, segment_id: str | None = None) -> bool:
    """The fold is a claim about the log, so it must reproduce."""
    a = fold_topology(events, segment_id=segment_id)
    b = fold_topology(list(events or ()), segment_id=segment_id)
    return a["topology_sha256"] == b["topology_sha256"]


# --- append-only sink --------------------------------------------------

_SINK_NAME = "subscribed_body.jsonl"


def _sink_path(explicit=None):
    from pathlib import Path

    if explicit is not None:
        return Path(explicit)
    try:
        from core.infra import paths as _paths

        return Path(_paths.logs_dir()) / _SINK_NAME
    except Exception:
        return Path("logs") / _SINK_NAME


def record(entry, *, sink_path=None) -> bool:
    """Append one segment or event. Never raises on the sense path."""
    import logging
    from pathlib import Path

    try:
        payload = entry.to_dict() if hasattr(entry, "to_dict") else dict(entry)
        path = Path(_sink_path(sink_path))
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")
        return True
    except Exception:  # pragma: no cover
        logging.getLogger(__name__).debug("body event append skipped", exc_info=True)
        return False


def read_all(*, sink_path=None) -> list[dict]:
    """READ-ONLY replay source, in written order."""
    from pathlib import Path

    try:
        path = Path(_sink_path(sink_path))
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
    except OSError:
        return []


@dataclass
class BoundedIngest:
    """Bounded buffering that cannot hide an unseen interval."""

    capacity: int
    dropped_count: int = 0
    first_dropped_sequence: int | None = None
    last_dropped_sequence: int | None = None
    _held: list = field(default_factory=list)

    def push(self, event: dict):
        if self.capacity <= 0:
            self._account(event)
            return event
        self._held.append(event)
        if len(self._held) > self.capacity:
            return self._account(self._held.pop(0))
        return None

    def _account(self, event):
        seq = int((event or {}).get("sequence", 0))
        self.dropped_count += 1
        if self.first_dropped_sequence is None:
            self.first_dropped_sequence = seq
        self.last_dropped_sequence = seq
        return event

    def held(self):
        return list(self._held)

    def to_dict(self) -> dict:
        return {
            "capacity": self.capacity,
            "dropped_count": self.dropped_count,
            "first_dropped_sequence": self.first_dropped_sequence,
            "last_dropped_sequence": self.last_dropped_sequence,
            "held_count": len(self._held),
        }
