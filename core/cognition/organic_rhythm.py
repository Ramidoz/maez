# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Organic physiology-driven consolidation & reflection rhythm (Pass 3A).

Replaces hardcoded human wristwatch schedules (03:00 local sleep consolidation,
23:00 local fixed 6-point journal template) with ONE adaptive pressure signal
driven by Maez's actual unconsolidated experience and live plastic-body
`consolidation_pressure`.

Design rules (Fable 5.2 + Opus 5.5 audit):
- Starting values (`threshold=0.55`, `backlog_scale=20.0`) are NOT permanent
  human rules: they move with consolidation results (fruitful pass -> go
  sooner; thin/empty/stub pass -> wait longer).
- Explicit infrastructure/survival boundaries only:
  - `MIN_RAW_FOR_CONSOLIDATION = 10` (matches `consolidate_daily`'s non-widening
    minimum so organic passes never re-summarize already-consolidated rows).
  - `MIN_COOLDOWN_S = 1800` (30m anti-thrash budget, exponentially backed off
    on consecutive failed/empty passes up to 8h).
  - `MAX_HOST_STRAIN = 0.70` and `OWNER_QUIET_S = 300` (avoid contending with
    active host load or live owner conversation).
  - `STARVATION_RAW_CEILING = 250` (explicit anti-starvation safety valve when
    healthy; disabled during failure backoff so failing runs never interrupt
    live owner chat).
  - `DIGEST_NOTICE_MIN_INTERVAL_S = 86400` (rate-limits owner Telegram digests
    and curiosity check-ins to at most once per 24h regardless of how many
    organic consolidations run).
- Reflection is NOT a separate clock loop: it is offered as an open invitation
  when a non-empty consolidation completes, and Maez may decline (`NOTHING_NOTABLE`).
- Mutual exclusion: `MAEZ_LEGACY_CLOCK_SCHEDULES=1` (`strict_env_flag`) selects
  the legacy 03:00/23:00 loops; default OFF runs organic rhythm exclusively.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
import threading
import time

from core.infra.env_flags import strict_env_flag

logger = logging.getLogger("maez.organic_rhythm")

LEGACY_CLOCK_FLAG = "MAEZ_LEGACY_CLOCK_SCHEDULES"
NOTHING_NOTABLE_SENTINEL = "NOTHING_NOTABLE"

# Infrastructure / survival bounds (NOT human psychology):
MIN_RAW_FOR_CONSOLIDATION: int = 10      # Avoid <10 duplicate 48h re-expansion
MIN_COOLDOWN_S: float = 1800.0           # 30m anti-thrash minimum spacing
MAX_FAILURE_BACKOFF_EXP: int = 4         # Up to 16x (8h) backoff on consecutive failures
MAX_HOST_STRAIN: float = 0.70            # Defer normal runs while host is heavily strained
OWNER_QUIET_S: float = 300.0             # Defer normal runs for 5m after owner speaks
STARVATION_RAW_CEILING: int = 250        # Safety valve against unbounded backlog
DIGEST_NOTICE_MIN_INTERVAL_S: float = 86400.0  # Owner Telegram digest / checkin cap (24h)

# Adaptive starting values & safe bounds (moved by consolidation yield):
INIT_THRESHOLD: float = 0.55
MIN_THRESHOLD: float = 0.25
MAX_THRESHOLD: float = 0.90

INIT_BACKLOG_SCALE: float = 20.0
MIN_BACKLOG_SCALE: float = 5.0
MAX_BACKLOG_SCALE: float = 200.0

try:
    from core import paths as _paths

    DEFAULT_STATE_PATH = _paths.memory_dir() / "organic_rhythm.json"
except Exception:
    DEFAULT_STATE_PATH = Path(__file__).resolve().parents[2] / "memory" / "organic_rhythm.json"


def legacy_clock_schedules_enabled() -> bool:
    """Fail-closed opt-in for legacy 03:00/23:00 wall-clock loops (default OFF)."""
    return strict_env_flag(LEGACY_CLOCK_FLAG)


def is_nothing_notable(text: str | None) -> bool:
    """Return True iff the model declined reflection with NOTHING_NOTABLE.

    Matches exact sentinel (ignoring whitespace/backticks/trailing punctuation)
    as well as a brief single-line decline starting with `NOTHING_NOTABLE`
    (e.g. "NOTHING_NOTABLE — quiet stretch"), while preserving substantive
    reflections that merely mention the token mid-sentence.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    cleaned = raw.strip("`\"'").strip().rstrip(".!?").strip()
    upper = cleaned.upper()
    if upper == NOTHING_NOTABLE_SENTINEL:
        return True
    if "\n" not in cleaned and len(cleaned) <= 80 and upper.startswith(NOTHING_NOTABLE_SENTINEL):
        rest = upper[len(NOTHING_NOTABLE_SENTINEL):]
        if not rest or rest[0] in (" ", ":", "-", "—", "–", ",", ".", ";", "("):
            return True
    return False


@dataclass(frozen=True)
class ConsolidationDecision:
    should_run: bool
    reason: str
    pressure: float
    raw_pressure: float
    plastic_pressure: float
    threshold: float
    backlog_scale: float
    raw_since_last: int


class OrganicRhythm:
    """Adaptive, persisted consolidation & reflection rhythm without human clocks."""

    def __init__(self, state_path: Path | str = DEFAULT_STATE_PATH) -> None:
        self.state_path = Path(state_path)
        self._lock = threading.RLock()
        self.threshold: float = INIT_THRESHOLD
        self.backlog_scale: float = INIT_BACKLOG_SCALE
        self.last_consolidation_ts: float = 0.0
        self.last_reflection_ts: float = 0.0
        self.last_digest_notice_ts: float = 0.0
        self.consecutive_failures: int = 0
        self.consolidations_run: int = 0
        self.consolidations_fruitful: int = 0
        self.reflections_offered: int = 0
        self.reflections_written: int = 0
        self.reflections_declined: int = 0
        self._load_locked()

    def _load_locked(self) -> None:
        if not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            t = float(data.get("threshold", INIT_THRESHOLD))
            s = float(data.get("backlog_scale", INIT_BACKLOG_SCALE))
            if math.isfinite(t):
                self.threshold = max(MIN_THRESHOLD, min(MAX_THRESHOLD, t))
            if math.isfinite(s):
                self.backlog_scale = max(MIN_BACKLOG_SCALE, min(MAX_BACKLOG_SCALE, s))
            self.last_consolidation_ts = max(0.0, float(data.get("last_consolidation_ts", 0.0)))
            self.last_reflection_ts = max(0.0, float(data.get("last_reflection_ts", 0.0)))
            self.last_digest_notice_ts = max(0.0, float(data.get("last_digest_notice_ts", 0.0)))
            self.consecutive_failures = max(0, int(data.get("consecutive_failures", 0)))
            self.consolidations_run = max(0, int(data.get("consolidations_run", 0)))
            self.consolidations_fruitful = max(0, int(data.get("consolidations_fruitful", 0)))
            self.reflections_offered = max(0, int(data.get("reflections_offered", 0)))
            self.reflections_written = max(0, int(data.get("reflections_written", 0)))
            self.reflections_declined = max(0, int(data.get("reflections_declined", 0)))
        except Exception as exc:
            logger.warning("OrganicRhythm state load failed (using defaults): %s", exc)

    def _save_locked(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(self.snapshot(), indent=2, sort_keys=True),
                encoding="utf-8",
            )
            tmp.replace(self.state_path)
        except Exception as exc:
            logger.debug("OrganicRhythm state save skipped: %s", exc)

    def seed_last_consolidation(self, ts: float) -> None:
        """Seed initial watermark from legacy last_consolidation.txt if never set."""
        with self._lock:
            if self.last_consolidation_ts <= 0.0 and ts > 0.0 and math.isfinite(ts):
                self.last_consolidation_ts = float(ts)
                self._save_locked()

    def effective_cooldown_s(self) -> float:
        with self._lock:
            exp = min(self.consecutive_failures, MAX_FAILURE_BACKOFF_EXP)
            return float(MIN_COOLDOWN_S * (2 ** exp))

    def should_emit_digest_notice(self, now_ts: float | None = None) -> bool:
        """Rate-limit owner Telegram digests & curiosity check-ins to <= 1 / 24h."""
        with self._lock:
            cur = time.time() if now_ts is None else float(now_ts)
            if self.last_digest_notice_ts <= 0.0:
                return True
            return (cur - self.last_digest_notice_ts) >= DIGEST_NOTICE_MIN_INTERVAL_S

    def record_digest_notice(self, now_ts: float | None = None) -> None:
        with self._lock:
            ts = time.time() if now_ts is None else float(now_ts)
            self.last_digest_notice_ts = max(self.last_digest_notice_ts, ts)
            self._save_locked()

    def evaluate_consolidation(
        self,
        *,
        raw_since_last: int,
        plastic_pressure: float = 0.0,
        elapsed_since_last_s: float | None = None,
        host_strain: float = 0.0,
        owner_idle_s: float = 9999.0,
        now_ts: float | None = None,
    ) -> ConsolidationDecision:
        """Evaluate whether memory consolidation should run right now (clock-free)."""
        with self._lock:
            raw_n = max(0, int(raw_since_last))
            p_plast = (
                max(0.0, min(1.0, float(plastic_pressure)))
                if math.isfinite(float(plastic_pressure))
                else 0.0
            )
            p_raw = float(raw_n / (raw_n + self.backlog_scale)) if raw_n > 0 else 0.0
            pressure = max(p_raw, p_plast) if raw_n >= MIN_RAW_FOR_CONSOLIDATION else 0.0

            cooldown_req = self.effective_cooldown_s()
            if elapsed_since_last_s is None:
                cur = time.time() if now_ts is None else float(now_ts)
                elapsed = (
                    max(0.0, cur - self.last_consolidation_ts)
                    if self.last_consolidation_ts > 0.0
                    else cooldown_req
                )
            else:
                elapsed = max(0.0, float(elapsed_since_last_s))

            if raw_n < MIN_RAW_FOR_CONSOLIDATION:
                reason = "no_unconsolidated_raw" if raw_n == 0 else "below_min_raw_batch"
                return ConsolidationDecision(
                    should_run=False,
                    reason=reason,
                    pressure=0.0,
                    raw_pressure=p_raw,
                    plastic_pressure=p_plast,
                    threshold=self.threshold,
                    backlog_scale=self.backlog_scale,
                    raw_since_last=raw_n,
                )

            if elapsed < cooldown_req:
                return ConsolidationDecision(
                    should_run=False,
                    reason="failure_backoff" if self.consecutive_failures > 0 else "cooldown",
                    pressure=pressure,
                    raw_pressure=p_raw,
                    plastic_pressure=p_plast,
                    threshold=self.threshold,
                    backlog_scale=self.backlog_scale,
                    raw_since_last=raw_n,
                )

            # Safety valve only bypasses host/owner guard when not already failing.
            starvation_override = (
                raw_n >= STARVATION_RAW_CEILING and self.consecutive_failures == 0
            )
            strain_val = float(host_strain) if math.isfinite(float(host_strain)) else 0.0
            idle_val = float(owner_idle_s) if math.isfinite(float(owner_idle_s)) else 0.0

            if not starvation_override and (
                strain_val >= MAX_HOST_STRAIN or idle_val < OWNER_QUIET_S
            ):
                return ConsolidationDecision(
                    should_run=False,
                    reason="host_busy_or_owner_active",
                    pressure=pressure,
                    raw_pressure=p_raw,
                    plastic_pressure=p_plast,
                    threshold=self.threshold,
                    backlog_scale=self.backlog_scale,
                    raw_since_last=raw_n,
                )

            if starvation_override:
                return ConsolidationDecision(
                    should_run=True,
                    reason="starvation_safety_valve",
                    pressure=pressure,
                    raw_pressure=p_raw,
                    plastic_pressure=p_plast,
                    threshold=self.threshold,
                    backlog_scale=self.backlog_scale,
                    raw_since_last=raw_n,
                )

            if pressure >= self.threshold:
                return ConsolidationDecision(
                    should_run=True,
                    reason="organic_pressure",
                    pressure=pressure,
                    raw_pressure=p_raw,
                    plastic_pressure=p_plast,
                    threshold=self.threshold,
                    backlog_scale=self.backlog_scale,
                    raw_since_last=raw_n,
                )

            return ConsolidationDecision(
                should_run=False,
                reason="below_threshold",
                pressure=pressure,
                raw_pressure=p_raw,
                plastic_pressure=p_plast,
                threshold=self.threshold,
                backlog_scale=self.backlog_scale,
                raw_since_last=raw_n,
            )

    def record_consolidation_result(
        self,
        *,
        raw_count: int,
        produced_summary: bool,
        summary_chars: int,
        is_quiet_stub: bool = False,
        now_ts: float | None = None,
    ) -> bool:
        """Adapt firing threshold, backlog scale, and failure backoff from real outcomes."""
        with self._lock:
            ts = time.time() if now_ts is None else float(now_ts)
            self.last_consolidation_ts = max(self.last_consolidation_ts, ts)
            self.consolidations_run += 1
            if produced_summary and not is_quiet_stub:
                self.consecutive_failures = 0
            else:
                self.consecutive_failures += 1

            fruitful = bool(
                produced_summary
                and not is_quiet_stub
                and int(summary_chars) >= 120
                and int(raw_count) >= MIN_RAW_FOR_CONSOLIDATION
            )
            if fruitful:
                self.consolidations_fruitful += 1
                self.threshold = max(MIN_THRESHOLD, round(self.threshold - 0.04, 4))
                self.backlog_scale = max(MIN_BACKLOG_SCALE, round(self.backlog_scale * 0.90, 2))
            else:
                self.threshold = min(MAX_THRESHOLD, round(self.threshold + 0.05, 4))
                self.backlog_scale = min(MAX_BACKLOG_SCALE, round(self.backlog_scale * 1.15, 2))
            self._save_locked()
            return fruitful

    def record_reflection_outcome(
        self,
        *,
        written: bool,
        now_ts: float | None = None,
    ) -> None:
        """Record reflection outcome diagnostically (never scored or rewarded)."""
        with self._lock:
            ts = time.time() if now_ts is None else float(now_ts)
            self.last_reflection_ts = max(self.last_reflection_ts, ts)
            self.reflections_offered += 1
            if written:
                self.reflections_written += 1
            else:
                self.reflections_declined += 1
            self._save_locked()

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            decline_rate = (
                round(self.reflections_declined / self.reflections_offered, 4)
                if self.reflections_offered > 0
                else None
            )
            return {
                "mode": "organic_rhythm",
                "threshold": self.threshold,
                "backlog_scale": self.backlog_scale,
                "last_consolidation_ts": self.last_consolidation_ts,
                "last_reflection_ts": self.last_reflection_ts,
                "last_digest_notice_ts": self.last_digest_notice_ts,
                "consecutive_failures": self.consecutive_failures,
                "consolidations_run": self.consolidations_run,
                "consolidations_fruitful": self.consolidations_fruitful,
                "reflections_offered": self.reflections_offered,
                "reflections_written": self.reflections_written,
                "reflections_declined": self.reflections_declined,
                "decline_rate": decline_rate,
            }
