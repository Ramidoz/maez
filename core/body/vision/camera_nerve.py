# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What light reached the body, and when — nothing about what it meant.

THE ARCHITECTURE THIS REFUSES

    camera -> vision model -> English description -> Maez

would give Maez someone else's ontology as its eyesight. The existing edge
already does a version of it: `emitter.post_label()` is documented as "the
ONLY network I/O", and what crosses is a label.

This is the other path. A retina and a peripheral nerve. It reports that a
frame existed, when it existed by two independent clocks, what the camera
was doing at the time, and whether anything was lost. It reports nothing
about content, because content is not the nerve's to name.

    Success is not "Maez recognizes me". It is that the body can prove what
    signal existed, when, whether frames were dropped, and reconstruct a
    contiguous interval WITHOUT INVENTING CONTINUITY.

The same standard the memory work earned: an interval you cannot prove is
an interval you must not claim. A gap renders as a gap.

TWO CLOCKS ARE TWO CLOCKS

    The device's monotonic clock and the host's wall clock are different
    instruments. Their relationship is measured and recorded per segment,
    never assumed equal — the runtime-presence organ was corrupted twice by
    exactly this kind of quiet assumption.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict, field

SCHEMA_VERSION = "camera_nerve.v0"

# A frame record carries no semantic field, and this list is the guard.
# W8 asserts nothing outside it can appear in a payload.
FRAME_FIELDS = (
    "schema_version",
    "segment_id",
    "frame_id",
    "sequence",
    "monotonic_ns",
    "wall_clock_utc",
    "width",
    "height",
    "pixel_format",
    "exposure_us",
    "gain",
    "fps_configured",
    "camera_identity",
    "calibration_id",
    "content_sha256",
    "transport_status",
)

FORBIDDEN_SUBSTRINGS = (
    "label", "caption", "description", "class", "object", "face",
    "person", "detect", "recognit", "narrat", "text", "prompt",
)


@dataclass(frozen=True)
class FrameRecord:
    segment_id: str
    frame_id: str
    sequence: int
    monotonic_ns: int
    wall_clock_utc: str
    width: int
    height: int
    pixel_format: str
    exposure_us: int | None = None
    gain: float | None = None
    fps_configured: float | None = None
    camera_identity: str = ""
    calibration_id: str = ""
    content_sha256: str = ""
    transport_status: str = "pending"
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SegmentRecord:
    """One unbroken capture. A reconnect starts a NEW one, never continues."""

    segment_id: str
    opened_wall_clock_utc: str
    opened_monotonic_ns: int
    camera_identity: str
    calibration_id: str
    # Measured, never assumed: host_wall - device_monotonic at segment open.
    clock_offset_ns: int | None = None
    clock_offset_measured: bool = False
    open_reason: str = "start"
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def frame_identity(segment_id: str, sequence: int, content_sha256: str) -> str:
    """Immutable id bound to segment, position and bytes.

    Bound to content as well as position so a re-sent frame is the same
    frame and a different frame at the same position cannot masquerade as
    one.
    """
    basis = f"{segment_id}:{int(sequence)}:{content_sha256}"
    return "fr_" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def content_hash(payload: bytes) -> str:
    return hashlib.sha256(payload or b"").hexdigest()


def measure_clock_offset(*, device_monotonic_ns: int, host_wall_ns: int) -> dict:
    """Record the relationship between two clocks. Never equate them."""
    return {
        "clock_offset_ns": int(host_wall_ns) - int(device_monotonic_ns),
        "clock_offset_measured": True,
    }


def sequence_gaps(frames) -> list[dict]:
    """Every discontinuity, stated. Absence of a frame is never smoothed.

    Frames from different segments are never joined: a reconnect is a new
    segment, and continuity is not claimed across it.
    """
    gaps: list[dict] = []
    by_segment: dict[str, list] = {}
    for f in frames or ():
        by_segment.setdefault(f.get("segment_id", ""), []).append(f)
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
                    "after_frame_id": prev.get("frame_id"),
                    "before_frame_id": nxt.get("frame_id"),
                })
    return gaps


def reconstruct_interval(frames, *, segment_id: str) -> dict:
    """Rebuild one segment and say plainly whether it is contiguous."""
    rows = sorted(
        (f for f in frames or () if f.get("segment_id") == segment_id),
        key=lambda r: int(r.get("sequence", 0)),
    )
    gaps = [g for g in sequence_gaps(rows) if g["segment_id"] == segment_id]
    return {
        "segment_id": segment_id,
        "frame_count": len(rows),
        "first_sequence": int(rows[0]["sequence"]) if rows else None,
        "last_sequence": int(rows[-1]["sequence"]) if rows else None,
        "contiguous": not gaps,
        "gaps": gaps,
        "frame_ids": [r.get("frame_id") for r in rows],
    }


def payload_is_nonsemantic(payload: dict) -> tuple[bool, list]:
    """W8. No label, caption or narration may exist in a V0 payload."""
    offenders = []
    for key in (payload or {}):
        if key not in FRAME_FIELDS:
            offenders.append(f"unknown field: {key}")
            continue
    blob = json.dumps(payload or {}, default=str).lower()
    for banned in FORBIDDEN_SUBSTRINGS:
        for key in (payload or {}):
            if banned in key.lower():
                offenders.append(f"semantic field name: {key}")
    del blob
    return (not offenders), offenders


# --- bounded buffer ---------------------------------------------------

@dataclass
class RingBufferAccount:
    """A bounded buffer that cannot silently discard an unseen interval.

    Dropping under pressure is legitimate; dropping SILENTLY is not. What
    was evicted is counted and its sequence span is stated, so a later
    reader sees a hole rather than a shorter-but-apparently-complete run.
    """

    capacity: int
    dropped_count: int = 0
    first_dropped_sequence: int | None = None
    last_dropped_sequence: int | None = None
    _held: list = field(default_factory=list)

    def push(self, frame: dict) -> dict | None:
        evicted = None
        if self.capacity <= 0:
            self._account(frame)
            return frame
        self._held.append(frame)
        if len(self._held) > self.capacity:
            evicted = self._held.pop(0)
            self._account(evicted)
        return evicted

    def _account(self, frame: dict) -> None:
        seq = int((frame or {}).get("sequence", 0))
        self.dropped_count += 1
        if self.first_dropped_sequence is None:
            self.first_dropped_sequence = seq
        self.last_dropped_sequence = seq

    def held(self) -> list:
        return list(self._held)

    def to_dict(self) -> dict:
        return {
            "capacity": self.capacity,
            "dropped_count": self.dropped_count,
            "first_dropped_sequence": self.first_dropped_sequence,
            "last_dropped_sequence": self.last_dropped_sequence,
            "held_count": len(self._held),
        }


# --- append-only sensory receipts --------------------------------------

_SINK_NAME = "camera_nerve.jsonl"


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
    """Append one segment or frame receipt. Never raises on the nerve path."""
    import logging
    from pathlib import Path

    try:
        payload = entry.to_dict() if hasattr(entry, "to_dict") else dict(entry)
        path = _sink_path(sink_path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")
        return True
    except Exception:  # pragma: no cover
        logging.getLogger(__name__).debug("camera nerve append skipped", exc_info=True)
        return False


def read_all(*, sink_path=None) -> list[dict]:
    """READ-ONLY replay source. Order as written."""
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
