# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Passive process-local wiring observations for the operator (ADR 0029, DNS §9).

Only poll samples the witness. A changed reading always replaces the cache,
but only wiring transitions merit a table or a line of telemetry.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import stat
from threading import RLock
from types import MappingProxyType

from core.body.live_schema_witness import (
    DEFAULT_SPECS,
    LiveBodySchemaWitness,
    OrganWiringState,
    Probe,
    SchemaSnapshot,
    diff_snapshots,
    render_compact_table,
    verify_organ_claim,
)

_LIMITS = {spec.organ_id: spec.slot_limit for spec in DEFAULT_SPECS}


@dataclass(frozen=True, slots=True)
class SchemaPollResult:
    snapshot: SchemaSnapshot
    delta: Mapping[str, tuple[OrganWiringState | None, OrganWiringState | None]]
    compact_table: str
    changed: bool


def _log_target(path: Path, policy: Callable[[Path], bool] | None) -> Path:
    path = Path(path).absolute()
    if policy is None:
        allowed = not {"memory", "logs"}.intersection(path.parts)
    else:
        try:
            allowed = policy(path) is True
        except Exception:
            allowed = False
    if not allowed or ".." in path.parts:
        raise ValueError("isolated shadow log required")
    if any(parent.is_symlink() for parent in reversed(path.parents)):
        raise ValueError("linked shadow log directory")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("isolated regular log required")
    return path


class LiveBodySchemaBridge:
    """A host may authorize a specific log path. No path means no filesystem I/O.

    The optional path_policy must explicitly accept the absolute path at
    construction and each append. Links are always refused.
    Probes follow LiveBodySchemaWitness's passive, nonblocking contract. An
    operator read takes the first sample lazily, then reuses the latest poll.
    Claim checks never sample and cannot corroborate anything before that.
    """

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        *,
        probes: Mapping[str, Probe] | None = None,
        log_path: Path | None = None,
        path_policy: Callable[[Path], bool] | None = None,
    ):
        self._witness = LiveBodySchemaWitness(env=env, probes=probes)
        self._log_path = None if log_path is None else _log_target(log_path, path_policy)
        self._policy = path_policy
        self._lock = RLock()
        self._last: SchemaPollResult | None = None
        self._observed_at = ""
        self.log_failures = 0

    def poll(self) -> SchemaPollResult:
        with self._lock:
            prev = self._last.snapshot if self._last is not None else None
            curr = self._witness.snapshot()
            self._observed_at = datetime.now(UTC).isoformat()
            delta = diff_snapshots(prev, curr)
            result = SchemaPollResult(
                curr,
                MappingProxyType(delta),
                render_compact_table(curr, prev) if delta else "",
                bool(delta),
            )
            self._last = result
            if result.changed and self._log_path is not None:
                try:
                    self._append_delta(self._log_path, result)
                except (OSError, ValueError):
                    # Keep the observation, never publish exceptions or retry on a quiet poll.
                    self.log_failures += 1
            return result

    def _append_delta(self, path: Path, result: SchemaPollResult) -> None:
        row = dict(
            snapshot_sha256=result.snapshot.snapshot_sha256,
            observed_at_utc=self._observed_at,
            delta=dict(result.delta),
            live_influence=False,
        )
        target = _log_target(path, self._policy)
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(target, flags, 0o600), "ab") as sink:
            info = os.fstat(sink.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("isolated regular log required")
            sink.write((json.dumps(row, separators=(",", ":")) + "\n").encode())
            sink.flush()
            os.fsync(sink.fileno())

    def operator_payload(self) -> dict:
        with self._lock:
            result = self._last or self.poll()
            snapshot = result.snapshot
            counts = Counter(snapshot.states.values())
            return {
                "snapshot_sha256": snapshot.snapshot_sha256,
                "observed_at_utc": self._observed_at,
                "counts": {state.value: counts[state] for state in OrganWiringState},
                "organs": [
                    {
                        "name": name,
                        "state": row.state.value,
                        "live_allowed": row.live_allowed,
                        "shadow_slots": row.evidence.shadow_slots,
                        "slot_limit": _LIMITS[name],
                        "note": "probe_unavailable" if row.enabled is None else "",
                    }
                    for name, row in snapshot.organs.items()
                ],
                "changed_organs": list(result.delta),
                "live_influence": False,
            }

    def verify_claim(self, organ: str, claimed_state: OrganWiringState | str) -> bool:
        with self._lock:
            return self._last is not None and verify_organ_claim(
                self._last.snapshot, organ, claimed_state
            )
