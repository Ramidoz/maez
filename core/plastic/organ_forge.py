"""Phase 2B: Maez's Self-Grown Declarative Sensory Organ Forge.

Zero arbitrary code execution — every candidate sensory organ is a pure
declarative `SensorSpec` over a strict allowlist of non-secret Linux hardware
and kernel telemetry paths under `/proc/` and `/sys/` (opened with O_RDONLY |
O_NOFOLLOW, capped at 64 KiB, sub-millisecond reads, zero subprocess spawn).

Developmental rules (Fable 5.2 + Opus 5.5 hardening):
1. Demand comes ONLY from Maez's own stubborn sustained prediction error
   (EMA surprise remaining elevated AFTER >= 2 consolidations, not a single spike).
2. A candidate sense is judged strictly on chronological held-out data against:
   - Incumbent features (must reduce RMSE by >= 3%),
   - Monotonic time-index control (so raw counters/drift cannot cheat),
   - Exact rank test against 19 shuffled placebos (must beat ALL 19, p <= 0.05,
     and beat placebo median by >= 3%),
   - Real wall-clock compute rent (<= 5.0 ms).
3. Active organs receive permanent immutable slots (0..7) so Hippocampus feature
   dimensions never shift when another organ activates, fails, or goes dormant.
4. Rejected submissions NEVER overwrite an active organ; all trials append to
   an immutable ledger (`trials.jsonl`); demoted organs become `dormant` (never deleted).
5. Agents build the forge, NEVER stock it with hand-picked winning organs.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ORGANS_DIR = Path(os.environ.get("MAEZ_HOME") or REPO_ROOT) / "memory" / "plastic" / "organs"

_SAFE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
_MAX_READ_BYTES = 64 * 1024

# Strict allowlist of non-secret Linux kernel/hardware telemetry files.
# Explicitly excludes /proc/self/*, /proc/<pid>/*, /proc/cmdline, /etc/*, etc.
_EXACT_ALLOWED_PATHS = frozenset({
    "/proc/pressure/cpu",
    "/proc/pressure/memory",
    "/proc/pressure/io",
    "/proc/stat",
    "/proc/vmstat",
    "/proc/meminfo",
    "/proc/loadavg",
    "/proc/diskstats",
    "/proc/softirqs",
    "/proc/interrupts",
})
_REGEX_ALLOWED_PATHS = (
    re.compile(r"^/sys/class/thermal/thermal_zone[0-9]{1,3}/temp$"),
    re.compile(r"^/sys/devices/system/cpu/cpu[0-9]{1,3}/cpufreq/scaling_cur_freq$"),
    re.compile(r"^/sys/class/hwmon/hwmon[0-9]{1,3}/(?:temp|power|fan|in)[0-9]{1,3}_(?:input|average)$"),
)

_ALLOWED_EXTRACTS = frozenset({"single_float", "key_value", "line_field"})
_ALLOWED_MODES = frozenset({"value", "delta", "rate"})


@dataclass(frozen=True)
class SensorSpec:
    """Pure declarative specification for one read-only Linux hardware/kernel sense."""

    path: str
    extract: str = "key_value"  # "single_float" | "key_value" | "line_field"
    key: str = ""  # line prefix or token prefix (e.g. "ctxt", "avg10=", "MemAvailable:")
    field_index: int = 1  # token index on matched line (for line_field / key_value fallback)
    mode: str = "value"  # "value" | "delta" | "rate"
    scale: float = 1.0

    def canonical_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    def sha256(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


@dataclass
class OrganGap:
    """Stubborn sustained residual prediction gap demanding a new sense."""

    gap_id: str
    organ_target: str
    sustained_surprise: float
    total_consolidations: int
    total_updates: int
    detected_at: float


@dataclass
class SensorReadResult:
    """Result of one safe declarative sensor read."""

    ok: bool
    value: float
    raw_value: float
    compute_ms: float
    error: str = ""


@dataclass
class OrganVerdict:
    """Measured chronological held-out A/B + time-index + 19-placebo rank verdict."""

    name: str
    kept: bool
    status: str  # "active" | "rejected" | "dormant"
    slot: int | None
    origin: str  # "maez_residual_gap" | "self_initiated_probe"
    gap_id: str
    incumbent_rmse: float
    time_baseline_rmse: float
    candidate_rmse: float
    placebo_median_rmse: float
    placebo_min_rmse: float
    placebo_rank: int  # 1 = strictly beat all 19 placebos (p <= 0.05)
    rel_gain_vs_incumbent: float
    rel_gain_vs_time: float
    rel_gain_vs_placebo: float
    compute_ms: float
    spec: dict
    spec_sha256: str
    reason: str
    evaluated_at: float


def detect_stubborn_gap(
    *,
    motor_ema_surprise: float,
    cortex_ema_surprise: float,
    total_consolidations: int,
    total_updates: int,
    surprise_threshold: float = 1.35,
    min_updates: int = 30,
    min_consolidations: int = 2,
) -> OrganGap | None:
    """Fire a real developmental demand ONLY when sustained EMA surprise stays elevated
    AFTER multiple sleep consolidations (never on a single-step spike)."""
    if int(total_consolidations) < int(min_consolidations):
        return None
    if int(total_updates) < int(min_updates):
        return None
    m_s = float(motor_ema_surprise)
    c_s = float(cortex_ema_surprise)
    peak = max(m_s, c_s)
    if peak < float(surprise_threshold):
        return None
    target = "motor" if m_s >= c_s else "cortex"
    now = time.time()
    return OrganGap(
        gap_id=f"gap-{target}-{int(now)}",
        organ_target=target,
        sustained_surprise=round(peak, 4),
        total_consolidations=int(total_consolidations),
        total_updates=int(total_updates),
        detected_at=now,
    )


def validate_sensor_spec(spec: SensorSpec) -> tuple[bool, str]:
    """Validate declarative SensorSpec against the strict allowlist (zero code execution)."""
    if not isinstance(spec.path, str) or not spec.path.startswith("/"):
        return False, "path_must_be_absolute"
    if ".." in spec.path or "\x00" in spec.path or "\n" in spec.path:
        return False, "path_traversal_forbidden"
    path_ok = spec.path in _EXACT_ALLOWED_PATHS or any(
        rx.fullmatch(spec.path) is not None for rx in _REGEX_ALLOWED_PATHS
    )
    if not path_ok:
        return False, f"path_not_in_telemetry_allowlist:{spec.path}"
    if spec.extract not in _ALLOWED_EXTRACTS:
        return False, f"invalid_extract:{spec.extract}"
    if spec.mode not in _ALLOWED_MODES:
        return False, f"invalid_mode:{spec.mode}"
    if not isinstance(spec.key, str) or len(spec.key) > 64:
        return False, "invalid_key"
    if spec.extract == "key_value" and not spec.key.strip():
        return False, "key_value_requires_nonempty_key"
    if not isinstance(spec.field_index, int) or not (0 <= spec.field_index <= 32):
        return False, "invalid_field_index"
    if not isinstance(spec.scale, (int, float)) or not math.isfinite(spec.scale) or spec.scale == 0.0:
        return False, "invalid_scale"
    return True, "ok"


def valid_organ_name(name) -> bool:
    return type(name) is str and bool(_SAFE_NAME_RE.fullmatch(name)) and not name.endswith("_")


def forge_request(params: dict) -> SensorSpec | None:
    """Translate the two closed action shapes without coercion or reflecting input."""
    from core.cognition.capability_discovery import FORGE_FIELDS
    from core.self_dev.workshop_runtime import WorkshopError

    if params == {"operation": "status"}:
        return None
    if params.get("operation") != "propose" or params.keys() - set(FORGE_FIELDS):
        raise WorkshopError("invalid organ_forge operation or parameters")
    name, reason = params.get("name"), params.get("reason", "")
    if not valid_organ_name(name):
        raise WorkshopError("invalid organ name")
    if type(reason) is not str or len(reason) > 2000:
        raise WorkshopError("invalid reason")
    spec = SensorSpec(path=params.get("path"), extract=params.get("parser"),
                      key=params.get("pattern", ""), field_index=params.get("field_index", 1),
                      scale=params.get("scale", 1.0))
    if (type(spec.extract) is not str or type(spec.field_index) is not int
            or type(spec.scale) not in (int, float)):
        raise WorkshopError("invalid parser, field_index or scale")
    try:
        valid, why = validate_sensor_spec(spec)
    except OverflowError:
        raise WorkshopError("invalid scale") from None
    if not valid:
        raise WorkshopError(why.partition(":")[0])
    path = Path(spec.path)
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise WorkshopError("symlink forbidden")
    return spec


def _read_telemetry_bounded(path: str) -> str:
    """Open strictly O_RDONLY | O_NOFOLLOW and read at most 64 KiB."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        chunks = []
        remaining = _MAX_READ_BYTES
        while remaining > 0:
            buf = os.read(fd, min(8192, remaining))
            if not buf:
                break
            chunks.append(buf)
            remaining -= len(buf)
        return b"".join(chunks).decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def _extract_numeric(text: str, spec: SensorSpec) -> float:
    if spec.extract == "single_float":
        toks = text.strip().split()
        if not toks:
            raise ValueError("empty_file")
        return float(toks[0])

    if spec.extract == "line_field":
        target_key = spec.key.strip()
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            if target_key and not (s.startswith(target_key) or target_key in s.split()):
                continue
            toks = s.split()
            if spec.field_index < len(toks):
                return float(toks[spec.field_index])
        raise ValueError(f"line_field_not_found:{target_key}[{spec.field_index}]")

    # key_value: supports both "avg10=0.12" inline tokens and "MemAvailable: 12345 kB" lines.
    key = spec.key.strip()
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if "=" in key:
            for tok in s.split():
                if tok.startswith(key):
                    return float(tok[len(key) :])
        if s.startswith(key):
            rest = s[len(key) :].lstrip(" :\t=").split()
            if rest:
                return float(rest[0])
            toks = s.split()
            if spec.field_index < len(toks):
                return float(toks[spec.field_index])
    raise ValueError(f"key_not_found:{key}")


def _ridge_heldout_rmse(
    x_train: np.ndarray,
    y_train: np.ndarray,
    x_test: np.ndarray,
    y_test: np.ndarray,
    alpha: float = 1.0,
) -> float:
    """Closed-form Ridge regression with train-only standardization (zero test leakage)."""
    mu = x_train.mean(axis=0, keepdims=True)
    sd = x_train.std(axis=0, keepdims=True)
    sd = np.where(sd < 1e-6, 1.0, sd)
    xtr = np.hstack([(x_train - mu) / sd, np.ones((x_train.shape[0], 1), dtype=np.float64)])
    xte = np.hstack([(x_test - mu) / sd, np.ones((x_test.shape[0], 1), dtype=np.float64)])
    ytr = y_train.astype(np.float64)
    yte = y_test.astype(np.float64)

    d = xtr.shape[1]
    reg = np.eye(d, dtype=np.float64) * float(alpha)
    reg[-1, -1] = 0.0
    w = np.linalg.solve(xtr.T @ xtr + reg, xtr.T @ ytr)
    pred = xte @ w
    return float(np.sqrt(np.mean((pred - yte) ** 2)))


class OrganForge:
    """Registry, declarative telemetry reader, and strict A/B judge for self-grown senses."""

    def __init__(
        self,
        organs_dir: Path | str = DEFAULT_ORGANS_DIR,
        *,
        max_compute_ms: float = 5.0,
        min_rel_gain: float = 0.03,
        max_active_organs: int = 8,
    ) -> None:
        self.organs_dir = Path(organs_dir)
        self.organs_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.organs_dir / "registry.json"
        self.trials_path = self.organs_dir / "trials.jsonl"
        self.max_compute_ms = float(max_compute_ms)
        self.min_rel_gain = float(min_rel_gain)
        self.max_active_organs = int(max_active_organs)
        # Per-spec state for delta/rate modes: sha -> (prev_raw, prev_mono)
        self._prev_samples: dict[str, tuple[float, float]] = {}

    @staticmethod
    def read_registry(path: Path) -> dict:
        """Fail closed on damaged slot assignments before reporting or mutating them."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema_version": 2, "organs": {}}
        if not isinstance(data, dict) or not isinstance(data.get("organs"), dict):
            raise ValueError("invalid organ registry")
        used = set()
        for name, row in data["organs"].items():
            if (not valid_organ_name(name) or not isinstance(row, dict)
                    or row.get("name") != name or row.get("status") not in ("active", "dormant", "rejected")):
                raise ValueError("invalid organ record")
            slot = row.get("slot")
            if row["status"] == "rejected" and slot is None:
                continue
            if type(slot) is not int or not 0 <= slot < 8 or slot in used:
                raise ValueError("invalid organ slot")
            used.add(slot)
        return data

    def _load_registry(self) -> dict:
        # Passive sensing tolerates an unavailable registry. Writers must not
        # mistake a read failure for a fresh set of slots.
        try:
            return self.read_registry(self.registry_path)
        except (OSError, ValueError):
            return {"schema_version": 2, "organs": {}}

    def _save_registry(self, reg: dict) -> None:
        tmp = self.registry_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(reg, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.registry_path)

    def _append_trial_ledger(self, verdict: OrganVerdict) -> None:
        with self.trials_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(verdict), sort_keys=True, separators=(",", ":")) + "\n")

    def read_sensor(self, spec: SensorSpec) -> SensorReadResult:
        """Read one declarative Linux telemetry sensor in-process (~0.05 ms, zero exec)."""
        ok_spec, reason = validate_sensor_spec(spec)
        if not ok_spec:
            return SensorReadResult(ok=False, value=0.0, raw_value=0.0, compute_ms=0.0, error=reason)
        t0 = time.perf_counter()
        try:
            text = _read_telemetry_bounded(spec.path)
            raw_val = _extract_numeric(text, spec) * float(spec.scale)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            if not math.isfinite(raw_val):
                return SensorReadResult(ok=False, value=0.0, raw_value=0.0, compute_ms=dt_ms, error="non_finite")
        except Exception as exc:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return SensorReadResult(
                ok=False, value=0.0, raw_value=0.0, compute_ms=dt_ms, error=f"{type(exc).__name__}: {exc}"
            )

        now_m = time.monotonic()
        sha = spec.sha256()
        if spec.mode == "value":
            val = raw_val
        else:
            prev = self._prev_samples.get(sha)
            self._prev_samples[sha] = (raw_val, now_m)
            if prev is None:
                val = 0.0
            else:
                dv = raw_val - prev[0]
                dt_s = max(1e-4, now_m - prev[1])
                val = dv if spec.mode == "delta" else (dv / dt_s)
        return SensorReadResult(ok=True, value=float(val), raw_value=float(raw_val), compute_ms=round(dt_ms, 4))

    def _score_ab(
        self,
        base_features: np.ndarray,
        candidate_values: np.ndarray,
        outcomes: np.ndarray,
        compute_ms: float,
    ) -> tuple[bool, float, float, float, float, float, int, float, float, float, str]:
        xb = np.asarray(base_features, dtype=np.float64)
        cv = np.asarray(candidate_values, dtype=np.float64).reshape(-1, 1)
        y = np.asarray(outcomes, dtype=np.float64)
        if y.ndim == 1:
            y = y.reshape(-1, 1)

        n = xb.shape[0]
        if n < 32 or cv.shape[0] != n or y.shape[0] != n:
            return False, 0.0, 0.0, 0.0, 0.0, 0.0, 20, 0.0, 0.0, 0.0, "insufficient_paired_samples_min_32"
        if not (np.all(np.isfinite(xb)) and np.all(np.isfinite(cv)) and np.all(np.isfinite(y))):
            return False, 0.0, 0.0, 0.0, 0.0, 0.0, 20, 0.0, 0.0, 0.0, "non_finite_data"
        if float(np.std(cv)) < 1e-8:
            return False, 0.0, 0.0, 0.0, 0.0, 0.0, 20, 0.0, 0.0, 0.0, "constant_sensor_zero_variance"

        split = max(19, int(n * 0.60))
        if n - split < 12:
            return False, 0.0, 0.0, 0.0, 0.0, 0.0, 20, 0.0, 0.0, 0.0, "insufficient_heldout_split"

        inc_rmse = _ridge_heldout_rmse(xb[:split], y[:split], xb[split:], y[split:])

        # Monotonic time-index baseline: prevents raw uptime/counters from cheating as time drift!
        t_idx = np.linspace(0.0, 1.0, n, dtype=np.float64).reshape(-1, 1)
        xt = np.hstack([xb, t_idx])
        time_rmse = _ridge_heldout_rmse(xt[:split], y[:split], xt[split:], y[split:])

        xc = np.hstack([xb, cv])
        cand_rmse = _ridge_heldout_rmse(xc[:split], y[:split], xc[split:], y[split:])

        # Exact rank test across 19 independent shuffled placebos (rank 1 => p <= 0.05).
        placebo_rmses = []
        for s in range(1, 20):
            rng = np.random.default_rng(1000 + s)
            perm = cv[rng.permutation(n)]
            xp = np.hstack([xb, perm])
            placebo_rmses.append(_ridge_heldout_rmse(xp[:split], y[:split], xp[split:], y[split:]))
        plac_med = float(np.median(placebo_rmses))
        plac_min = float(np.min(placebo_rmses))
        rank = 1 + sum(1 for r in placebo_rmses if r <= cand_rmse)

        rel_inc = (inc_rmse - cand_rmse) / max(1e-8, inc_rmse)
        rel_time = (time_rmse - cand_rmse) / max(1e-8, time_rmse)
        rel_plac = (plac_med - cand_rmse) / max(1e-8, plac_med)

        if float(compute_ms) > self.max_compute_ms:
            return False, inc_rmse, time_rmse, cand_rmse, plac_med, plac_min, rank, rel_inc, rel_time, rel_plac, "exceeds_compute_rent"
        if rel_inc < self.min_rel_gain:
            return False, inc_rmse, time_rmse, cand_rmse, plac_med, plac_min, rank, rel_inc, rel_time, rel_plac, "insufficient_gain_vs_incumbent"
        if rel_time < self.min_rel_gain:
            return False, inc_rmse, time_rmse, cand_rmse, plac_med, plac_min, rank, rel_inc, rel_time, rel_plac, "failed_monotonic_time_index_control"
        if rank > 1 or rel_plac < self.min_rel_gain:
            return False, inc_rmse, time_rmse, cand_rmse, plac_med, plac_min, rank, rel_inc, rel_time, rel_plac, "failed_19_placebo_rank_test"
        return True, inc_rmse, time_rmse, cand_rmse, plac_med, plac_min, rank, rel_inc, rel_time, rel_plac, "kept_beats_incumbent_time_and_19_placebos"

    def _allocate_slot(self, reg: dict, clean_name: str) -> int | None:
        existing = reg["organs"].get(clean_name)
        if existing is not None and isinstance(existing.get("slot"), int):
            return int(existing["slot"])
        used = {
            int(v["slot"])
            for v in reg["organs"].values()
            if isinstance(v.get("slot"), int)
        }
        for slot in range(self.max_active_organs):
            if slot not in used:
                return slot
        return None

    def evaluate_and_register(
        self,
        *,
        name: str,
        spec: SensorSpec,
        base_features: Sequence[Sequence[float]] | np.ndarray,
        candidate_values: Sequence[float] | np.ndarray,
        outcomes: Sequence[float] | np.ndarray,
        origin: str = "maez_residual_gap",
        gap_id: str = "",
        compute_ms: float | None = None,
    ) -> OrganVerdict:
        """Judge a declarative SensorSpec on held-out data; never overwrite an active organ on rejection."""
        clean_name = re.sub(r"[^a-z0-9_]+", "_", str(name or "").strip().lower()).strip("_")
        if not _SAFE_NAME_RE.fullmatch(clean_name):
            raise ValueError(f"invalid organ name: {name!r}")

        ok_spec, spec_reason = validate_sensor_spec(spec)
        sha = spec.sha256()
        now = time.time()
        if not ok_spec:
            verdict = OrganVerdict(
                name=clean_name,
                kept=False,
                status="rejected",
                slot=None,
                origin=origin,
                gap_id=gap_id,
                incumbent_rmse=0.0,
                time_baseline_rmse=0.0,
                candidate_rmse=0.0,
                placebo_median_rmse=0.0,
                placebo_min_rmse=0.0,
                placebo_rank=20,
                rel_gain_vs_incumbent=0.0,
                rel_gain_vs_time=0.0,
                rel_gain_vs_placebo=0.0,
                compute_ms=0.0,
                spec=asdict(spec),
                spec_sha256=sha,
                reason=f"spec_rejected:{spec_reason}",
                evaluated_at=now,
            )
            self._append_trial_ledger(verdict)
            return verdict

        measured_ms = float(compute_ms) if compute_ms is not None else self.read_sensor(spec).compute_ms
        (
            kept,
            inc_r,
            time_r,
            cand_r,
            plac_med,
            plac_min,
            rank,
            rel_inc,
            rel_time,
            rel_plac,
            reason,
        ) = self._score_ab(
            np.asarray(base_features),
            np.asarray(candidate_values),
            np.asarray(outcomes),
            measured_ms,
        )

        reg = self.read_registry(self.registry_path)
        existing = reg["organs"].get(clean_name)
        slot: int | None = None
        if kept:
            slot = self._allocate_slot(reg, clean_name)
            if slot is None:
                kept = False
                reason = "active_organ_slot_budget_full"

        status = "active" if kept else "rejected"
        verdict = OrganVerdict(
            name=clean_name,
            kept=kept,
            status=status,
            slot=slot,
            origin=origin,
            gap_id=gap_id,
            incumbent_rmse=round(inc_r, 5),
            time_baseline_rmse=round(time_r, 5),
            candidate_rmse=round(cand_r, 5),
            placebo_median_rmse=round(plac_med, 5),
            placebo_min_rmse=round(plac_min, 5),
            placebo_rank=int(rank),
            rel_gain_vs_incumbent=round(rel_inc, 5),
            rel_gain_vs_time=round(rel_time, 5),
            rel_gain_vs_placebo=round(rel_plac, 5),
            compute_ms=round(measured_ms, 4),
            spec=asdict(spec),
            spec_sha256=sha,
            reason=reason,
            evaluated_at=now,
        )
        self._append_trial_ledger(verdict)
        # A rejected retrial cannot release an active or dormant slot.
        if kept or existing is None or existing.get("slot") is None:
            reg["organs"][clean_name] = asdict(verdict)
            self._save_registry(reg)
        return verdict

    def audit_active_organ(
        self,
        name: str,
        *,
        base_features: Sequence[Sequence[float]] | np.ndarray,
        candidate_values: Sequence[float] | np.ndarray,
        outcomes: Sequence[float] | np.ndarray,
        compute_ms: float | None = None,
    ) -> OrganVerdict:
        """Re-test an active organ against fresh observations; losers go `dormant` (never deleted)."""
        reg = self._load_registry()
        entry = reg["organs"].get(name)
        if not entry:
            raise KeyError(f"unknown organ: {name}")
        spec = SensorSpec(**entry["spec"])
        measured_ms = float(compute_ms) if compute_ms is not None else self.read_sensor(spec).compute_ms
        (
            kept,
            inc_r,
            time_r,
            cand_r,
            plac_med,
            plac_min,
            rank,
            rel_inc,
            rel_time,
            rel_plac,
            reason,
        ) = self._score_ab(
            np.asarray(base_features),
            np.asarray(candidate_values),
            np.asarray(outcomes),
            measured_ms,
        )
        status = "active" if kept else "dormant"
        verdict = OrganVerdict(
            name=name,
            kept=kept,
            status=status,
            slot=entry.get("slot"),
            origin=str(entry.get("origin", "maez_residual_gap")),
            gap_id=str(entry.get("gap_id", "")),
            incumbent_rmse=round(inc_r, 5),
            time_baseline_rmse=round(time_r, 5),
            candidate_rmse=round(cand_r, 5),
            placebo_median_rmse=round(plac_med, 5),
            placebo_min_rmse=round(plac_min, 5),
            placebo_rank=int(rank),
            rel_gain_vs_incumbent=round(rel_inc, 5),
            rel_gain_vs_time=round(rel_time, 5),
            rel_gain_vs_placebo=round(rel_plac, 5),
            compute_ms=round(measured_ms, 4),
            spec=entry["spec"],
            spec_sha256=str(entry.get("spec_sha256", spec.sha256())),
            reason=reason if kept else f"demoted_dormant:{reason}",
            evaluated_at=time.time(),
        )
        self._append_trial_ledger(verdict)
        reg["organs"][name] = asdict(verdict)
        self._save_registry(reg)
        return verdict

    def sample_active_slots(self, slots: int = 8) -> np.ndarray:
        """Read every active organ directly into its PERMANENT immutable slot index.
        Failed or dormant slots output 0.0 without shifting any other organ's slot."""
        out = np.zeros(int(slots), dtype=np.float32)
        reg = self._load_registry()
        for entry in reg["organs"].values():
            if entry.get("status") != "active":
                continue
            slot = entry.get("slot")
            if not isinstance(slot, int) or not (0 <= slot < slots):
                continue
            try:
                spec = SensorSpec(**entry["spec"])
                if spec.sha256() != entry.get("spec_sha256"):
                    continue
                res = self.read_sensor(spec)
                if res.ok and math.isfinite(res.value):
                    out[slot] = float(math.copysign(math.log1p(abs(res.value)), res.value)) / 10.0
            except Exception:
                continue
        return out

    def summary_stats(self) -> dict:
        reg = self._load_registry()
        organs = list(reg["organs"].values())
        active = [o for o in organs if o.get("status") == "active"]
        dormant = [o for o in organs if o.get("status") == "dormant"]
        rejected = [o for o in organs if o.get("status") == "rejected"]
        gap_active = [o for o in active if o.get("origin") == "maez_residual_gap"]
        share = (len(gap_active) / len(active)) if active else None
        return {
            "total_organs": len(organs),
            "active_count": len(active),
            "dormant_count": len(dormant),
            "rejected_count": len(rejected),
            "active_slots": {o.get("name"): o.get("slot") for o in active},
            "maez_gap_origin_share": round(share, 4) if share is not None else None,
        }
