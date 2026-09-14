# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Capacity governor — enforce a budget, and never hide what it cost.

The runtime qualification measured ≈29 GB/day from a naive 1 Hz full-payload
regime. *What may be dropped without damaging a coverage claim* is Core's
ruling; this module is only the mechanism that can enforce whatever contract
Core approves, and the one rule the runtime does own:

    A cap that quietly samples less is a lie about coverage.

So every enforcement here is loud. When the governor refuses a record it writes
a `runtime.capacity_event@1` naming the budget, the counts, and the span of what
was refused. When a cadence changes it writes the change, the reason, and both
intervals. There is no code path that reduces sampling without a record, and a
test asserts the absence rather than trusting the docstring.

The governor never decides that a refusal is a coverage gap. It reports
`refused_records`, `refused_bytes` and the interval; Core reads those and rules.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = "runtime.capacity_event@1"

ADMITTED = "admitted"
REFUSED_BYTE_BUDGET = "refused_byte_budget"
REFUSED_RECORD_BUDGET = "refused_record_budget"
REFUSED_DISK_FLOOR = "refused_disk_floor"

#: Enforcement modes. `refuse` stops admitting and says so; `cadence_change`
#: changes the interval and says so. There is deliberately no silent mode.
MODE_REFUSE = "refuse"
MODE_CADENCE_CHANGE = "cadence_change"


@dataclass
class Budget:
    """What the runtime was told it may spend. Core sets these numbers."""
    bytes_per_hour: int | None = None
    records_per_hour: int | None = None
    max_total_bytes: int | None = None
    min_free_disk_bytes: int | None = None

    def to_dict(self):
        return {"bytes_per_hour": self.bytes_per_hour,
                "records_per_hour": self.records_per_hour,
                "max_total_bytes": self.max_total_bytes,
                "min_free_disk_bytes": self.min_free_disk_bytes}


@dataclass
class _Window:
    started_mono: float
    bytes_admitted: int = 0
    records_admitted: int = 0
    bytes_refused: int = 0
    records_refused: int = 0
    first_refusal_wall: str | None = None
    last_refusal_wall: str | None = None
    refusal_reasons: dict = field(default_factory=dict)


def _wall() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class CapacityGovernor:
    """Admits or refuses records against a budget, and records every refusal."""

    def __init__(self, *, budget: Budget, sink_path, channel_id: str,
                 window_seconds: float = 3600.0, disk_path=None, clock=time.monotonic):
        self.budget = budget
        self.sink_path = Path(sink_path)
        self.sink_path.parent.mkdir(parents=True, exist_ok=True)
        self.channel_id = channel_id
        self.window_seconds = float(window_seconds)
        self.disk_path = Path(disk_path) if disk_path else self.sink_path.parent
        self._clock = clock
        self._window = _Window(started_mono=self._clock())
        self.total_bytes = 0
        self.total_records = 0
        self.cadence_changes: list = []
        self._sequence = 0

    # ── records ──────────────────────────────────────────────────────
    def _emit(self, event: str, **fields) -> dict:
        self._sequence += 1
        rec = {"schema": SCHEMA, "event": event, "channel_id": self.channel_id,
               "sequence": self._sequence, "wall_utc": _wall(),
               "mono_s": round(self._clock(), 6), "budget": self.budget.to_dict()}
        rec.update(fields)
        with self.sink_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True, separators=(",", ":"), default=str) + "\n")
        return rec

    def _roll_window_if_due(self) -> None:
        now = self._clock()
        if now - self._window.started_mono < self.window_seconds:
            return
        w = self._window
        if w.records_refused:
            self._emit("window_closed_with_refusals",
                       window_seconds=self.window_seconds,
                       admitted_records=w.records_admitted, admitted_bytes=w.bytes_admitted,
                       refused_records=w.records_refused, refused_bytes=w.bytes_refused,
                       refusal_reasons=dict(w.refusal_reasons),
                       refused_span={"first": w.first_refusal_wall, "last": w.last_refusal_wall})
        self._window = _Window(started_mono=now)

    def _free_disk_bytes(self) -> int | None:
        try:
            import shutil as _sh
            return _sh.disk_usage(self.disk_path).free
        except OSError:
            return None

    # ── the one decision ─────────────────────────────────────────────
    def admit(self, record_bytes: int) -> dict:
        """May this record be written? Returns a decision naming its reason.

        A refusal is always recorded. The caller may not write a refused record,
        and may not quietly write a smaller one instead — `note_cadence_change`
        exists for that and writes its own evidence.
        """
        self._roll_window_if_due()
        w = self._window
        n = int(record_bytes)
        reason = None

        if self.budget.max_total_bytes is not None and \
                self.total_bytes + n > self.budget.max_total_bytes:
            reason = REFUSED_BYTE_BUDGET
        elif self.budget.bytes_per_hour is not None:
            elapsed_h = max((self._clock() - w.started_mono) / 3600.0, 1e-9)
            allowance = self.budget.bytes_per_hour * min(elapsed_h, 1.0) \
                if elapsed_h < 1.0 else self.budget.bytes_per_hour
            if w.bytes_admitted + n > allowance:
                reason = REFUSED_BYTE_BUDGET
        if reason is None and self.budget.records_per_hour is not None:
            elapsed_h = max((self._clock() - w.started_mono) / 3600.0, 1e-9)
            allowance = self.budget.records_per_hour * min(elapsed_h, 1.0) \
                if elapsed_h < 1.0 else self.budget.records_per_hour
            if w.records_admitted + 1 > allowance:
                reason = REFUSED_RECORD_BUDGET
        if reason is None and self.budget.min_free_disk_bytes is not None:
            free = self._free_disk_bytes()
            if free is not None and free - n < self.budget.min_free_disk_bytes:
                reason = REFUSED_DISK_FLOOR

        if reason is None:
            w.bytes_admitted += n
            w.records_admitted += 1
            self.total_bytes += n
            self.total_records += 1
            return {"decision": ADMITTED, "bytes": n}

        w.bytes_refused += n
        w.records_refused += 1
        w.refusal_reasons[reason] = w.refusal_reasons.get(reason, 0) + 1
        stamp = _wall()
        w.first_refusal_wall = w.first_refusal_wall or stamp
        w.last_refusal_wall = stamp
        rec = self._emit("record_refused", reason=reason, bytes=n,
                         refused_records_this_window=w.records_refused,
                         refused_bytes_this_window=w.bytes_refused,
                         admitted_records_this_window=w.records_admitted,
                         admitted_bytes_this_window=w.bytes_admitted,
                         free_disk_bytes=self._free_disk_bytes())
        return {"decision": reason, "bytes": n, "record": rec}

    def note_cadence_change(self, *, channel_id: str, from_interval_s: float,
                            to_interval_s: float, reason: str) -> dict:
        """Record a cadence change. The ONLY sanctioned way to sample less.

        Calling this does not change anything by itself; the caller applies the
        new interval. What it guarantees is that no interval ever changes
        without a durable record naming both values and the reason.
        """
        change = {"channel_id": channel_id, "from_interval_s": float(from_interval_s),
                  "to_interval_s": float(to_interval_s), "reason": reason,
                  "wall_utc": _wall()}
        self.cadence_changes.append(change)
        return self._emit("cadence_changed", **change)

    def close(self) -> dict:
        """Close the window and emit the final accounting, refusals included."""
        w = self._window
        return self._emit(
            "governor_closed",
            admitted_records=w.records_admitted, admitted_bytes=w.bytes_admitted,
            refused_records=w.records_refused, refused_bytes=w.bytes_refused,
            refusal_reasons=dict(w.refusal_reasons),
            refused_span={"first": w.first_refusal_wall, "last": w.last_refusal_wall},
            total_records=self.total_records, total_bytes=self.total_bytes,
            cadence_changes=list(self.cadence_changes),
            note=("refused_records and the span are raw facts; whether they constitute a "
                  "coverage gap is Core's ruling, not this governor's"))


def project(*, bytes_observed: int, seconds_observed: float) -> dict:
    """Straight-line projection from a measured window. No smoothing, no guess."""
    if seconds_observed <= 0:
        return {"basis": "no window", "bytes_per_hour": None, "bytes_per_day": None}
    per_hour = bytes_observed * 3600.0 / seconds_observed
    return {
        "basis": f"{bytes_observed} bytes in {round(seconds_observed, 2)} s, straight-line",
        "bytes_per_hour": int(per_hour),
        "bytes_per_day": int(per_hour * 24),
        "gb_per_day": round(per_hour * 24 / 1e9, 2),
    }


def horizon(*, bytes_per_day: float, free_bytes: int) -> dict:
    """How long the current free space lasts at this rate. Arithmetic only."""
    if bytes_per_day <= 0:
        return {"days": None, "basis": "rate is zero or negative"}
    return {"days": round(free_bytes / bytes_per_day, 1),
            "basis": f"{free_bytes} free bytes / {int(bytes_per_day)} bytes per day"}
