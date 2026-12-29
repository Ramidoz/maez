"""Live runtime bridge connecting Maez's Plastic Organs to the daemon & Qwen.

Implements TWO specialized non-LLM neural organs coupled through a raw 16-D
continuous latent bus (Phase 3a proto-neuralese — zero English words between them):
1. `brain` (`body_brain.pt`): Silicon Motor Brain (12-D body -> 16-D `z_body` ->
   4-D physical silicon motor outcome). Learns physical CPU/RAM/workload dynamics.
2. `cortex_brain` (`cortex_brain.pt`): Cortex & RTX 4090 GPU Brain (28-D input:
   12-D live host+GPU vitals CONCATENATED directly with `z_body` 16-D from the
   Motor Brain -> predicts real Qwen/action latency & GPU/host deltas).

Engineering properties:
- Stored under <repo_root>/memory/plastic/ (worktree-safe, never inside core/).
- Non-blocking hot paths: daemon/actions enqueue to a quiet background PyTorch
  worker thread (bounded intra-op threads, async GPU polling).
- Advisory flock + corrupt-checkpoint quarantine: multi-process safe (daemon + CLI).
- Autonomic homeostatic sleep consolidation when pressure saturates (>= 0.85).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import queue
import sys
import threading
import time

import numpy as np
import torch

from core.plastic.physiology_loop import AUTONOMIC_CONSOLIDATE_PRESSURE
from core.plastic.body_regulator import Allocation, THREAD_CAP, WORKSHOP_CORES
from core.plastic.host_body import thermal_headroom_c

from core.plastic.memory_brain import DEFAULT_RAW_DIM, PlasticHippocampus
from core.plastic.motor import STRATEGIES, WORKLOADS, encode_action, execute_workload, run_autonomous_step
from core.plastic.neuromodulator import (
    EpisodeDecision,
    EpisodeOutcome,
    LiveNeuromodulator,
    PreCallState,
    SampledBroadcast,
    build_pre_call_state,
)
from core.plastic.organ_forge import OrganForge, SensorSpec, detect_stubborn_gap, valid_organ_name, validate_sensor_spec
from core.plastic.senses import BODY_DIM, SENSOR_SCHEMA_VERSION, BodySnapshot, sense_body
from core.plastic.world_model import LATENT_DIM, ConsolidationReport, LearnStep, PlasticBodyBrain

logger = logging.getLogger("maez.plastic")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = Path(os.environ.get("MAEZ_HOME") or REPO_ROOT) / "memory" / "plastic"
CORTEX_BODY_DIM = BODY_DIM + LATENT_DIM  # 12-D live host/GPU vitals + 16-D z_body latent bus

_LIVE_LOCK = threading.Lock()
_TRANSITION_CACHE_MAX_AGE_S = 15.0
_LIVE_ORGAN: LivePlasticOrgan | None = None


def live_plastic_active() -> bool:
    """Active in live Maez daemon/runtime; off in tests & scratch scripts unless opted in."""
    flag = os.environ.get("MAEZ_PLASTIC_BODY_ENABLED")
    if flag is not None:
        return flag.strip().lower() in ("1", "true", "yes", "on")
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    main_mod = sys.modules.get("__main__")
    main_file = str(getattr(main_mod, "__file__", "") or "")
    if "unittest" in main_file or "pytest" in main_file or any(
        "unittest" in arg or "pytest" in arg for arg in sys.argv[:2]
    ):
        return False
    return any(
        tag in main_file
        for tag in ("maez_daemon.py", "web_interface.py", "telegram", "core/plastic/cli.py")
    )


def bound_plastic_threads() -> None:
    """Bound the daemon's initial PyTorch pool before starting worker threads."""
    if not live_plastic_active():
        return
    try:
        if torch.get_num_threads() > THREAD_CAP:
            torch.set_num_threads(THREAD_CAP)
    except RuntimeError:
        logger.warning("Could not limit initial PyTorch threads", exc_info=True)


def _encode_cortex_action(
    action_kind: str,
    size_hint: float,
    server_prompt_ms: float | None = None,
) -> np.ndarray:
    """Stable 8-D numerical encoding for live Qwen/daemon/action calls."""
    digest = hashlib.blake2b(action_kind.encode("utf-8"), digest_size=5).digest()
    hashed = [(b / 255.0) for b in digest]
    size_feat = min(1.5, math.log1p(max(0.0, float(size_hint))) / 14.0)
    is_llm = 1.0 if ("reason" in action_kind or "llm" in action_kind or "chat" in action_kind) else 0.0
    has_prompt_ms = 1.0 if (server_prompt_ms is not None and server_prompt_ms > 0) else 0.0
    return np.array([size_feat, is_llm, has_prompt_ms, *hashed], dtype=np.float32)


class LivePlasticOrgan:
    """Thread-safe, flock-locked, non-blocking live manager for Maez's coupled plastic organs."""

    def __init__(
        self,
        state_dir: Path | str = DEFAULT_STATE_DIR,
        *,
        save_every: int = 5,
        start_worker: bool = False,
    ):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ckpt_path = self.state_dir / "body_brain.pt"
        self.cortex_ckpt_path = self.state_dir / "cortex_brain.pt"
        self.memory_ckpt_path = self.state_dir / "memory_brain.pt"
        self.organ_forge = OrganForge(organs_dir=self.state_dir / "organs")
        self.neuromodulator = LiveNeuromodulator(state_dir=self.state_dir)
        self.meta_path = self.state_dir / "live_state.json"
        self.lock_path = self.state_dir / ".plastic.lock"
        self.save_every = max(1, int(save_every))
        self._lock = threading.RLock()
        self._unsaved = 0
        self._loaded_mtime_ns = 0
        self._cortex_loaded_mtime_ns = 0
        self._memory_loaded_mtime_ns = 0
        self._last_hippo_entropy: float = 0.0
        self._last_hippo_corr_norm: float = 0.0
        self._cached_trans_stats: tuple[float, dict | None] = (0.0, None)
        self._prev_cortex_feedback: tuple[PreCallState, SampledBroadcast, float] | None = None
        self._prev_motor_feedback: tuple[PreCallState, SampledBroadcast, float] | None = None
        self._cached_nm_snapshot: dict = {}
        self._queue: queue.Queue[dict] = queue.Queue(maxsize=256)
        self._worker: threading.Thread | None = None
        self._worker_busy = False
        self._allocation = Allocation()
        self._regulation_mode = "inactive"
        self._worker_threads = 0
        self._replayed = 0
        self._probe_credit = 0.0
        self._stop = threading.Event()

        # Non-blocking cached hardware/GPU snapshot refreshed by the background worker
        self._latest_snap: BodySnapshot = sense_body(include_gpu=False)
        self._latest_snap_mono: float = time.monotonic()

        with self._file_lock():
            self.brain, self._loaded_mtime_ns = self._load_or_quarantine_locked(
                self.ckpt_path,
                factory=lambda: PlasticBodyBrain(),
            )
            self.cortex_brain, self._cortex_loaded_mtime_ns = self._load_or_quarantine_locked(
                self.cortex_ckpt_path,
                factory=lambda: PlasticBodyBrain(body_dim=CORTEX_BODY_DIM),
            )
            self.memory_brain, self._memory_loaded_mtime_ns = self._load_or_quarantine_locked(
                self.memory_ckpt_path,
                loader=PlasticHippocampus.load,
                factory=lambda: PlasticHippocampus(raw_dim=DEFAULT_RAW_DIM, z_body_dim=LATENT_DIM),
            )
            self.memory_brain.archive_path = self.state_dir / "memory_traces_archive.jsonl"
            self._refresh_cached_nm_snapshot_locked()

        if start_worker:
            self._ensure_worker()

    @contextmanager
    def _file_lock(self):
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _load_or_quarantine_locked(
        self,
        path: Path,
        *,
        factory,
        loader=PlasticBodyBrain.load,
    ):
        if not path.exists():
            return factory(), 0
        try:
            st = path.stat()
            brain = loader(path)
            loaded_schema = int(getattr(brain, "sensor_schema_version", 1))
            if loaded_schema != SENSOR_SCHEMA_VERSION:
                # Non-destructive recoding transition (Decision 12): archive old-coordinate
                # weights & replay rather than mixing coordinates or firing a fake body shift!
                archive = path.with_name(f"{path.name}.schema_v{loaded_schema}.archive.{int(time.time())}")
                try:
                    path.replace(archive)
                    logger.info(
                        "Archived plastic checkpoint %s (sensor_schema v%d -> v%d) -> %s; "
                        "starting clean in recoded sensor coordinates (no fake body shift)",
                        path.name,
                        loaded_schema,
                        SENSOR_SCHEMA_VERSION,
                        archive.name,
                    )
                except OSError:
                    logger.warning("Failed to archive legacy-schema checkpoint %s", path.name)
                return factory(), 0
            return brain, st.st_mtime_ns
        except Exception as exc:
            quarantine = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
            try:
                path.replace(quarantine)
                logger.warning(
                    "Quarantined unreadable plastic checkpoint to %s (%s); starting fresh",
                    quarantine,
                    exc,
                )
            except OSError:
                logger.warning("Failed to quarantine unreadable plastic checkpoint (%s)", exc)
            return factory(), 0

    def _sync_from_disk_locked(self) -> None:
        if self.ckpt_path.exists():
            mtime = self.ckpt_path.stat().st_mtime_ns
            if mtime > self._loaded_mtime_ns:
                self.brain, self._loaded_mtime_ns = self._load_or_quarantine_locked(
                    self.ckpt_path, factory=lambda: PlasticBodyBrain()
                )
        if self.cortex_ckpt_path.exists():
            cmtime = self.cortex_ckpt_path.stat().st_mtime_ns
            if cmtime > self._cortex_loaded_mtime_ns:
                self.cortex_brain, self._cortex_loaded_mtime_ns = self._load_or_quarantine_locked(
                    self.cortex_ckpt_path,
                    factory=lambda: PlasticBodyBrain(body_dim=CORTEX_BODY_DIM),
                )
        if self.memory_ckpt_path.exists():
            mmtime = self.memory_ckpt_path.stat().st_mtime_ns
            if mmtime > self._memory_loaded_mtime_ns:
                self.memory_brain, self._memory_loaded_mtime_ns = self._load_or_quarantine_locked(
                    self.memory_ckpt_path,
                    loader=PlasticHippocampus.load,
                    factory=lambda: PlasticHippocampus(raw_dim=DEFAULT_RAW_DIM, z_body_dim=LATENT_DIM),
                )
                self.memory_brain.archive_path = self.state_dir / "memory_traces_archive.jsonl"

    def _body_latent_from_vec_locked(self, bvec: np.ndarray) -> np.ndarray:
        """Re-encode any raw 12-D body vector into the Motor Brain's CURRENT 16-D latent space."""
        neutral_action = encode_action(WORKLOADS[0], 0.25, STRATEGIES[0])
        return self.brain.predict(np.asarray(bvec[:BODY_DIM], dtype=np.float32), neutral_action).latent

    def _body_latent_locked(self, snap: BodySnapshot) -> np.ndarray:
        """Compute current 16-D non-English body latent vector `z_body` (Phase 3a Latent Bus)."""
        return self._body_latent_from_vec_locked(snap.to_vector())

    def _should_flush_locked(self) -> bool:
        total = self.brain.total_updates + self.cortex_brain.total_updates
        # Flush every step for the first 10 updates so early life is immediately durable
        threshold = 1 if total <= 10 else self.save_every
        return self._unsaved >= threshold

    @staticmethod
    def _sustained_surprise(brain: PlasticBodyBrain, window: int = 16) -> float:
        recent = list(getattr(brain, "_recent", ()))
        if len(recent) < 8:
            return 0.0
        return float(np.median([float(item[2]) for item in recent[-window:]]))

    def _active_organ_vector_locked(self, slots: int = 8) -> np.ndarray:
        """Read active declarative sensors directly into their permanent immutable slots (<0.1ms)."""
        return self.organ_forge.sample_active_slots(slots=slots)

    def _flush_locked(self, *, include_gpu: bool = False) -> None:
        self.brain.save(self.ckpt_path)
        self._loaded_mtime_ns = self.ckpt_path.stat().st_mtime_ns
        self.cortex_brain.save(self.cortex_ckpt_path)
        self._cortex_loaded_mtime_ns = self.cortex_ckpt_path.stat().st_mtime_ns
        self.memory_brain.save(self.memory_ckpt_path)
        self._memory_loaded_mtime_ns = self.memory_ckpt_path.stat().st_mtime_ns

        snap = sense_body(include_gpu=include_gpu)
        self._latest_snap = snap
        self._latest_snap_mono = time.monotonic()

        ph = self.brain.physiology
        cph = self.cortex_brain.physiology
        mst = self.memory_brain.snapshot_stats()
        forge_stats = self.organ_forge.summary_stats()
        gap = self._organ_gap()
        meta = {
            "updated_at": time.time(),
            "motor_updates": ph.total_updates,
            "cortex_updates": cph.total_updates,
            "hippocampus_updates": mst["total_updates"],
            "hippocampus_traces": mst["trace_count"],
            "hippocampus_archived_traces": mst["archived_trace_count"],
            "hippocampus_memory_gain": mst["ema_memory_gain"],
            "hippocampus_tau": mst["tau"],
            "organ_forge": {
                **forge_stats,
                "stubborn_gap": gap.gap_id if gap is not None else None,
            },
            "neuromodulator": self.neuromodulator.snapshot_stats(),
            "total_updates": ph.total_updates + cph.total_updates + mst["total_updates"],
            "total_consolidations": (
                ph.total_consolidations + cph.total_consolidations + mst["total_consolidations"]
            ),
            "body_epoch": max(ph.body_epoch, cph.body_epoch),
            "surprise": round(max(ph.surprise, cph.surprise), 4),
            "curiosity_pressure": round(max(ph.curiosity_pressure, cph.curiosity_pressure), 4),
            "consolidation_pressure": round(max(ph.consolidation_pressure, cph.consolidation_pressure), 4),
            "body_shift_felt": bool(ph.body_shift_felt or cph.body_shift_felt),
            "latent_bus_dim": LATENT_DIM,
            "body": {
                "allowed_cpus": snap.allowed_cpus,
                "cpu_pct": round(snap.cpu_pct, 1),
                "ram_pct": round(snap.ram_pct, 1),
                "gpu_util_pct": round(snap.gpu_util_pct, 1),
                "gpu_vram_used_mb": round(snap.gpu_vram_used_mb, 1),
                "gpu_vram_total_mb": round(snap.gpu_vram_total_mb, 1),
                "gpu_temp_c": round(snap.gpu_temp_c, 1),
                "gpu_power_w": round(snap.gpu_power_w, 1),
            },
        }
        tmp = self.meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.meta_path)
        self._unsaved = 0

    def apply_regulation(self, allocation: Allocation, *, mode: str = "policy") -> None:
        """Publish targets only. The worker applies them between jobs."""
        self._allocation = allocation
        self._regulation_mode = mode

    def regulation_snapshot(self) -> dict:
        snap = self._latest_snap
        return dict(
            headroom=1.0 - snap.gpu_thermal_ratio,
            strain=snap.strain,
            cpu_load=snap.cpu_pct / 100.0,
            ram_pressure=snap.ram_pct / 100.0,
            consolidation_pressure=self._cached_nm_snapshot["consolidation_pressure"],
            telemetry_fresh=snap.gpu_fresh(),
            replayed=self._replayed,
            pending=self._queue.qsize(),
            worker_ready=self._worker_threads == self._allocation.plastic_torch_threads,
        )

    def presence_vitals(self) -> dict:
        """Cached measurements only. An expired temperature has no known margin."""
        snap = self._latest_snap
        fresh = snap.gpu_fresh()
        return dict(
            gpu_temp_c=snap.gpu_temp_c if fresh else None,
            gpu_headroom_c=thermal_headroom_c(snap.gpu_temp_c, snap.gpu_temp_limit_c) if fresh else None,
            strain=snap.strain if fresh else None,
            consolidation_pressure=self._cached_nm_snapshot.get("consolidation_pressure"),
        )

    def _admit_quiet_probe(self) -> bool:
        # Fractional admission only at real quiet-probe opportunities.
        duty = self._allocation.background_duty
        credit = self._probe_credit + min(1.0, max(0.0, duty))
        self._probe_credit = credit % 1.0
        return credit >= 1.0

    def _sync_worker_threads(self):
        # Treat PyTorch's intra-op setting as process-wide. Applying it from
        # the worker does not guarantee a private pool on every backend.
        target = max(1, min(THREAD_CAP, int(self._allocation.plastic_torch_threads)))
        try:
            if torch.get_num_threads() != target:
                torch.set_num_threads(target)
            self._worker_threads = torch.get_num_threads()
        except RuntimeError:
            self._worker_threads = 0

    def _ensure_worker(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(
                target=self._worker_loop,
                name="maez-plastic-body-brain",
                daemon=True,
            )
            self._worker.start()

    def _consolidate_if_due(self) -> None:
        # Check between jobs too. A busy queue or zero probe duty must never
        # veto saturated Motor or Cortex replay.
        with self._lock:
            pressure = max(
                self.brain.physiology.consolidation_pressure,
                self.cortex_brain.physiology.consolidation_pressure,
            )
        if pressure >= AUTONOMIC_CONSOLIDATE_PRESSURE:
            self._worker_busy = True
            try:
                report = self.consolidate(steps=24)
                self._replayed += report.samples_replayed
            finally:
                self._worker_busy = False

    def _worker_loop(self) -> None:
        self._sync_worker_threads()
        # Prime live GPU vitals immediately in the background (never blocking daemon startup!)
        try:
            snap = sense_body(include_gpu=True)
            with self._lock:
                self._latest_snap = snap
                self._latest_snap_mono = time.monotonic()
                self._refresh_cached_nm_snapshot_locked()
        except Exception:
            pass

        while not self._stop.is_set():
            self._sync_worker_threads()
            try:
                self._consolidate_if_due()
            except Exception:
                logger.debug("autonomic consolidation failed", exc_info=True)
            try:
                item = self._queue.get(timeout=2.0)
            except queue.Empty:
                # Refresh GPU vitals periodically (~every 5s).
                try:
                    now_m = time.monotonic()
                    if now_m - self._latest_snap_mono >= 5.0:
                        snap = sense_body(include_gpu=True)
                        with self._lock:
                            self._latest_snap = snap
                            self._latest_snap_mono = now_m
                            self._refresh_cached_nm_snapshot_locked()
                except Exception:
                    logger.debug("plastic worker idle tick skipped", exc_info=True)
                continue

            self._worker_busy = True
            try:
                self._sync_worker_threads()
                kind = item.get("kind", "action")
                if kind == "quiet_probe":
                    if self._allocation.background_duty <= 0:
                        continue
                    self.probe_body(
                        workload=item["workload"],
                        size_scale=item["size_scale"],
                    )
                else:
                    self.observe_action(
                        action_kind=item["action_kind"],
                        duration_ms=item["duration_ms"],
                        size_hint=item["size_hint"],
                        server_prompt_ms=item.get("server_prompt_ms"),
                        ok=item["ok"],
                        body_before=item["body_before"],
                        body_after=item["body_after"],
                        organ_slots_before=item.get("organ_slots_before"),
                        include_gpu=True,
                    )
            except Exception:
                logger.debug("async plastic job skipped", exc_info=True)
            finally:
                self._worker_busy = False
                self._queue.task_done()

    @property
    def worker_idle(self) -> bool:
        return (not self._worker_busy) and self._queue.empty()

    def physiology_snapshot(self) -> dict:
        """Zero-block live snapshot of combined physiology + latest GPU vitals for pacing & doorman."""
        with self._lock:
            ph = self.brain.physiology
            cph = self.cortex_brain.physiology
            snap = self._latest_snap
            age_s = time.monotonic() - self._latest_snap_mono
            return {
                "gpu_temp_c": float(snap.gpu_temp_c),
                "gpu_temp_limit_c": float(snap.gpu_temp_limit_c),
                "strain": float(snap.strain),
                "surprise": float(max(ph.surprise, cph.surprise)),
                "curiosity_pressure": float(max(ph.curiosity_pressure, cph.curiosity_pressure)),
                "consolidation_pressure": float(max(ph.consolidation_pressure, cph.consolidation_pressure)),
                "body_shift_felt": bool(ph.body_shift_felt or cph.body_shift_felt),
                "body_epoch": int(ph.body_epoch + cph.body_epoch),
                "total_updates": int(ph.total_updates + cph.total_updates),
                "motor_updates": int(ph.total_updates),
                "cortex_updates": int(cph.total_updates),
                "worker_idle": self.worker_idle,
                "telemetry_fresh": age_s < 30.0 and snap.gpu_fresh(),
            }

    def enqueue_quiet_probe(self, *, workload: str = "hash_scan", size_scale: float = 0.08) -> bool:
        """Non-blocking submission of a lightweight non-LLM silicon body probe during quiet skips."""
        self._ensure_worker()
        if not self.worker_idle or not self._admit_quiet_probe():
            return False
        try:
            self._queue.put_nowait(
                {"kind": "quiet_probe", "workload": workload, "size_scale": float(size_scale)}
            )
            return True
        except queue.Full:
            return False

    def enqueue_action(
        self,
        *,
        action_kind: str,
        duration_ms: float,
        size_hint: float = 0.0,
        server_prompt_ms: float | None = None,
        ok: bool = True,
        body_before: BodySnapshot | None = None,
        body_after: BodySnapshot | None = None,
        organ_slots_before: np.ndarray | None = None,
    ) -> bool:
        """Non-blocking submission for hot daemon/action paths (returns in microseconds)."""
        self._ensure_worker()
        after = body_after or sense_body(include_gpu=False)
        before = body_before or after
        try:
            self._queue.put_nowait(
                {
                    "kind": "action",
                    "action_kind": action_kind,
                    "duration_ms": float(duration_ms),
                    "size_hint": float(size_hint),
                    "server_prompt_ms": server_prompt_ms,
                    "ok": bool(ok),
                    "body_before": before,
                    "body_after": after,
                    "organ_slots_before": organ_slots_before,
                }
            )
            return True
        except queue.Full:
            return False

    def _cached_transition_summary(self) -> dict | None:
        """Non-blocking cached snapshot of Organ #4 calibration (refreshed <= every 15s)."""
        now_m = time.monotonic()
        ts, cached = self._cached_trans_stats
        if now_m - ts < _TRANSITION_CACHE_MAX_AGE_S:
            return cached
        summary = None
        try:
            from core.plastic.transition_learner import get_live_transition_learner

            summary = get_live_transition_learner(state_dir=self.state_dir).calibration_summary()
        except Exception:
            summary = None
        self._cached_trans_stats = (now_m, summary)
        return summary

    def _refresh_cached_nm_snapshot_locked(self) -> None:
        """Atomically publish a lock-free immutable snapshot for hot-path neuromodulation.

        Called ONLY on the background worker / training thread while `self._lock` is
        already held, so LLM call sites (`build_neuromod_state`) never wait on training
        locks or run forward passes on the caller thread.
        """
        snap = self._latest_snap
        ph = self.brain.physiology
        cph = self.cortex_brain.physiology
        z_body = self._body_latent_locked(snap)
        c_act = _encode_cortex_action("daemon_cycle", 1024.0, server_prompt_ms=None)
        c_in = np.concatenate([snap.to_vector(), z_body], axis=0)
        c_pred = self.cortex_brain.predict(c_in, c_act)
        hippo_valid = self.memory_brain.total_updates > 0
        self._cached_nm_snapshot = {
            "snap_mono": float(self._latest_snap_mono),
            "z_body": z_body.copy(),
            "surprise": float(max(ph.surprise, cph.surprise)),
            "strain": float(snap.strain),
            "curiosity_pressure": float(max(ph.curiosity_pressure, cph.curiosity_pressure)),
            "consolidation_pressure": float(max(ph.consolidation_pressure, cph.consolidation_pressure)),
            "cortex_pred_log_ms": float(c_pred.predicted_log_ms),
            "cortex_epistemic": float(c_pred.uncertainty_scalar),
            "hippo_valid": bool(hippo_valid),
            "hippo_ent": float(self._last_hippo_entropy) if hippo_valid else 0.0,
            "hippo_corr": float(self._last_hippo_corr_norm) if hippo_valid else 0.0,
            "hippo_gain": float(self.memory_brain.ema_memory_gain) if hippo_valid else 0.0,
            "gpu_vram_total_mb": float(snap.gpu_vram_total_mb),
            "gpu_vram_used_mb": float(snap.gpu_vram_used_mb),
            "gpu_temp_c": float(snap.gpu_temp_c),
            "gpu_temp_limit_c": float(snap.gpu_temp_limit_c),
            "gpu_util_pct": float(snap.gpu_util_pct),
            "gpu_power_w": float(snap.gpu_power_w),
            "gpu_power_limit_w": float(snap.gpu_power_limit_w),
        }

    def build_neuromod_state(
        self,
        *,
        surface: str,
        input_chars: int = 0,
    ) -> PreCallState:
        """Lock-free capture of an immutable 40-D wordless state snapshot BEFORE inference.

        Reads ONLY the atomically published pre-call snapshot — zero lock waits,
        zero PyTorch forward passes on the caller thread, zero post-call backfill.
        """
        if surface == "owner_reply":
            ts, summary = self._cached_trans_stats
            trans_summary = summary if time.monotonic() - ts < _TRANSITION_CACHE_MAX_AGE_S else None
        else:
            trans_summary = self._cached_transition_summary()
        cached = self._cached_nm_snapshot  # atomic dict reference read (lock-free!)
        if not cached:
            return build_pre_call_state(surface=surface, input_chars=int(input_chars))

        age_s = time.monotonic() - float(cached.get("snap_mono", 0.0))
        vram_tot = float(cached.get("gpu_vram_total_mb", 0.0))
        gpu_valid = bool(age_s < 30.0 and vram_tot > 0.0)
        vram_ratio = float(cached.get("gpu_vram_used_mb", 0.0) / vram_tot) if gpu_valid else 0.0

        trans_valid = False
        wit_ll, wit_n = 0.0, 0
        att_ll, att_n = 0.0, 0
        if isinstance(trans_summary, dict) and int(trans_summary.get("total_scored", 0)) > 0:
            wit = trans_summary.get("lived_witnessed") or {}
            att = trans_summary.get("attempt_only") or {}
            wit_n = int(wit.get("count", 0) or 0)
            att_n = int(att.get("count", 0) or 0)
            wit_ll = float(wit.get("empirical_mean_logloss") or 0.0)
            att_ll = float(att.get("empirical_mean_logloss") or 0.0)
            trans_valid = (wit_n + att_n) > 0

        return build_pre_call_state(
            surface=surface,
            z_body=cached["z_body"],
            surprise=float(cached["surprise"]),
            strain=float(cached["strain"]),
            curiosity_pressure=float(cached["curiosity_pressure"]),
            consolidation_pressure=float(cached["consolidation_pressure"]),
            cortex_pred_log_ms=float(cached["cortex_pred_log_ms"]),
            cortex_epistemic=float(cached["cortex_epistemic"]),
            hippo_attn_entropy=float(cached["hippo_ent"]),
            hippo_corr_norm=float(cached["hippo_corr"]),
            hippo_memory_gain=float(cached["hippo_gain"]),
            trans_witnessed_logloss=wit_ll,
            trans_witnessed_n=wit_n,
            trans_attempt_logloss=att_ll,
            trans_attempt_n=att_n,
            gpu_temp_c=float(cached["gpu_temp_c"]),
            gpu_temp_limit_c=float(cached.get("gpu_temp_limit_c", 0.0)),
            gpu_util_pct=float(cached["gpu_util_pct"]),
            gpu_vram_ratio=vram_ratio,
            gpu_power_w=float(cached["gpu_power_w"]),
            gpu_power_limit_w=float(cached.get("gpu_power_limit_w", 0.0)),
            input_chars=int(input_chars),
            gpu_valid=gpu_valid,
            hippo_valid=bool(cached["hippo_valid"]),
            transition_valid=trans_valid,
        )

    def begin_inference_episode(
        self,
        *,
        surface: str,
        input_chars: int = 0,
        base_temperature: float = 0.7,
        base_max_iters: int = 1,
        allow_active: bool = False,
    ) -> EpisodeDecision:
        """Select one episode-level cortical posture from Maez's live wordless state."""
        st = self.build_neuromod_state(surface=surface, input_chars=input_chars)
        return self.neuromodulator.begin_episode(
            state=st,
            base_temperature=base_temperature,
            base_max_iters=base_max_iters,
            allow_active=allow_active,
        )

    def finish_inference_episode(
        self,
        *,
        episode_id: str,
        tool_total: int = 0,
        tool_succeeded: int = 0,
        tool_failed: int = 0,
        tool_pending: int = 0,
        parse_errors: int = 0,
        truncations: int = 0,
        exhausted_iters: bool = False,
        heartbeat_ok: bool = False,
        nomination_ok: bool | None = None,
        backend_error: bool = False,
        preempted: bool = False,
        latency_ms: float = 0.0,
        gpu_temp_before_c: float | None = None,
    ) -> EpisodeOutcome:
        """Record objective post-episode consequences and train the neuromodulator."""
        gpu_delta = 0.0
        if gpu_temp_before_c is not None and gpu_temp_before_c > 0.0:
            cur_temp = float(self._cached_nm_snapshot.get("gpu_temp_c", 0.0))
            if cur_temp > 0.0:
                gpu_delta = cur_temp - float(gpu_temp_before_c)
        return self.neuromodulator.finish_episode(
            episode_id=episode_id,
            tool_total=tool_total,
            tool_succeeded=tool_succeeded,
            tool_failed=tool_failed,
            tool_pending=tool_pending,
            parse_errors=parse_errors,
            truncations=truncations,
            exhausted_iters=exhausted_iters,
            heartbeat_ok=heartbeat_ok,
            nomination_ok=nomination_ok,
            backend_error=backend_error,
            preempted=preempted,
            latency_ms=latency_ms,
            gpu_temp_delta_c=gpu_delta,
        )

    def observe_action(
        self,
        *,
        action_kind: str,
        duration_ms: float,
        size_hint: float = 0.0,
        server_prompt_ms: float | None = None,
        ok: bool = True,
        body_before: BodySnapshot | None = None,
        body_after: BodySnapshot | None = None,
        organ_slots_before: np.ndarray | None = None,
        include_gpu: bool = False,
        save_now: bool = False,
    ) -> LearnStep:
        """Feed real live Qwen/action execution into `cortex_brain` via the 16-D `z_body` latent bus."""
        after = body_after or sense_body(include_gpu=include_gpu)
        before = body_before or after
        if include_gpu and before.gpu_vram_total_mb == 0.0:
            # Enrich fast pre-action CPU snapshot with latest cached GPU vitals
            with self._lock:
                g = self._latest_snap
            before = BodySnapshot(
                timestamp=before.timestamp,
                allowed_cpus=before.allowed_cpus,
                total_cpus=before.total_cpus,
                cpu_pct=before.cpu_pct,
                load_1m=before.load_1m,
                ram_pct=before.ram_pct,
                ram_total_gb=before.ram_total_gb,
                gpu_util_pct=g.gpu_util_pct,
                gpu_vram_used_mb=g.gpu_vram_used_mb,
                gpu_vram_total_mb=g.gpu_vram_total_mb,
                gpu_temp_c=g.gpu_temp_c,
                gpu_power_w=g.gpu_power_w,
                gpu_sm_mhz=g.gpu_sm_mhz,
                gpu_power_limit_w=g.gpu_power_limit_w,
                gpu_sm_max_mhz=g.gpu_sm_max_mhz,
                gpu_temp_limit_c=g.gpu_temp_limit_c,
            )

        action_vec = _encode_cortex_action(action_kind, size_hint, server_prompt_ms)
        gpu_temp_delta = (after.gpu_temp_c - before.gpu_temp_c) / 20.0 if (after.gpu_temp_c > 0 and before.gpu_temp_c > 0) else 0.0
        prompt_target = (
            float(math.log1p(max(0.0, server_prompt_ms)))
            if (server_prompt_ms is not None and server_prompt_ms > 0)
            else float(max(-1.0, min(1.0, (after.cpu_pct - before.cpu_pct) / 100.0)))
        )
        outcome_vec = np.array(
            [
                float(math.log1p(max(0.0, duration_ms))),
                prompt_target,
                float(max(-1.0, min(1.0, (after.ram_pct - before.ram_pct) / 100.0))),
                float(max(-1.0, min(1.0, (after.strain - before.strain) + gpu_temp_delta + (0.0 if ok else 0.5)))),
            ],
            dtype=np.float32,
        )

        nm_surface = "daemon_cycle" if "daemon" in action_kind else "tool_planner"
        nm_state = self.build_neuromod_state(surface=nm_surface, input_chars=int(size_hint))
        organ_gains_active = os.environ.get("MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE", "1").strip() == "1"
        sampled_bc = self.neuromodulator.sample_organ_broadcast(
            nm_state,
            explore=organ_gains_active,
            force_control=(None if organ_gains_active else True),
        )
        bcast = sampled_bc.signals
        with self._lock, self._file_lock():
            self._sync_from_disk_locked()
            # Direct non-English latent coupling: feed motor brain's 16-D z_body straight into cortex_brain & memory_brain!
            z_body = self._body_latent_locked(before)
            coupled_input = np.concatenate([before.to_vector(), z_body], axis=0)
            step = self.cortex_brain.observe_and_learn(
                coupled_input,
                action_vec,
                outcome_vec,
                lr_scale=bcast.plasticity_gain,
            )
            # Organ #3 (Plastic Hippocampus): uniform 4-D physical consequence vector
            # [log_duration_ms, ram_delta_norm, strain_delta, gpu_temp_delta + err_flag]
            # with live z_body re-encoding so coordinates never drift as Motor Brain evolves.
            hippo_outcome = np.array(
                [
                    float(math.log1p(max(0.0, duration_ms))),
                    float(max(-1.0, min(1.0, (after.ram_pct - before.ram_pct) / 100.0))),
                    float(max(-1.0, min(1.0, after.strain - before.strain))),
                    float(max(-1.0, min(1.0, gpu_temp_delta + (0.0 if ok else 0.5)))),
                ],
                dtype=np.float32,
            )
            organ_slots_act = (
                np.asarray(organ_slots_before, dtype=np.float32)[:8]
                if organ_slots_before is not None
                else np.zeros(8, dtype=np.float32)
            )
            if organ_slots_act.size < 8:
                organ_slots_act = np.pad(organ_slots_act, (0, 8 - organ_slots_act.size))
            hippo_raw = np.concatenate(
                [
                    before.to_vector(),
                    action_vec,
                    np.array([1.0, 0.0], dtype=np.float32),
                    organ_slots_act,
                    np.zeros(DEFAULT_RAW_DIM - BODY_DIM - len(action_vec) - 2 - len(organ_slots_act), dtype=np.float32),
                ],
                axis=0,
            )
            h_rep = self.memory_brain.observe_transition(
                trace_id=f"act-{int(time.time() * 1000)}-{self.memory_brain.total_updates}",
                raw_vec=hippo_raw,
                z_body=z_body,
                actual_outcome=hippo_outcome,
                metadata={"kind": action_kind, "ok": bool(ok)},
                train_steps=1,
                z_encoder=self._body_latent_from_vec_locked,
                precision_scale=bcast.precision_gain,
            )
            self._last_hippo_entropy = float(h_rep.entropy)
            self._last_hippo_corr_norm = float(h_rep.correction_norm)
            # Credit OUT-OF-SAMPLE pre-update Cortex RMSE on THIS step to the PREVIOUS
            # step's applied plasticity gain (strictly separated from Motor & arousal!).
            pre_rmse = math.sqrt(max(0.0, float(step.raw_mse)))
            if self._prev_cortex_feedback is not None:
                prev_st, prev_samp, prev_applied = self._prev_cortex_feedback
                self.neuromodulator.observe_organ_feedback(
                    organ="cortex",
                    state=prev_st,
                    sampled=prev_samp,
                    applied_gain=prev_applied,
                    next_pre_rmse=pre_rmse,
                )
            self._prev_cortex_feedback = (nm_state, sampled_bc, float(step.applied_lr_scale))
            # Hippocampus pre-update loss_base vs loss_mem credits precision ONLY!
            self.neuromodulator.observe_organ_feedback(
                organ="hippocampus",
                state=nm_state,
                sampled=sampled_bc,
                applied_gain=float(bcast.precision_gain),
                hippo_pre_loss_base=float(h_rep.loss_base),
                hippo_pre_loss_mem=float(h_rep.loss_mem),
            )
            self._refresh_cached_nm_snapshot_locked()
            self._unsaved += 1
            if save_now or self._should_flush_locked():
                self._flush_locked(include_gpu=include_gpu)
            return step

    def consolidate(self, *, steps: int = 24) -> ConsolidationReport:
        """Maez-initiated consolidation ("sleep") across motor, cortex, and associative hippocampus."""
        with self._lock, self._file_lock():
            self._sync_from_disk_locked()
            r_motor = self.brain.consolidate(steps=steps)
            r_cortex = self.cortex_brain.consolidate(steps=steps)
            r_hippo = self.memory_brain.consolidate(
                steps=steps, z_encoder=self._body_latent_from_vec_locked
            )
            self._flush_locked(include_gpu=True)
            self._refresh_cached_nm_snapshot_locked()
            return ConsolidationReport(
                steps=steps,
                samples_replayed=r_motor.samples_replayed + r_cortex.samples_replayed + r_hippo.samples_replayed,
                loss_before=round(r_motor.loss_before + r_cortex.loss_before + r_hippo.loss_before, 6),
                loss_after=round(r_motor.loss_after + r_cortex.loss_after + r_hippo.loss_after, 6),
                pressure_before=max(r_motor.pressure_before, r_cortex.pressure_before),
                pressure_after=max(r_motor.pressure_after, r_cortex.pressure_after),
            )

    def probe_body(self, *, workload: str = "hash_scan", size_scale: float = 0.25) -> dict:
        """Run one reversible physical silicon probe on the Motor Brain and update weights."""
        if workload not in WORKLOADS:
            workload = WORKLOADS[0]
        size_clamped = float(min(0.5, max(0.05, size_scale)))
        nm_state = self.build_neuromod_state(surface="daemon_cycle", input_chars=0)
        organ_gains_active = os.environ.get("MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE", "1").strip() == "1"
        sampled_bc = self.neuromodulator.sample_organ_broadcast(
            nm_state,
            explore=organ_gains_active,
            force_control=(None if organ_gains_active else True),
        )
        bcast = sampled_bc.signals
        with self._lock, self._file_lock():
            self._sync_from_disk_locked()
            before = sense_body(include_gpu=True)
            z_body_before = self._body_latent_locked(before)
            # Capture self-grown sensory organ slots STRICTLY BEFORE executing the workload
            # so post-workload kernel telemetry never leaks into pre-action predictions.
            organ_slots_before_probe = self._active_organ_vector_locked(slots=8)
            step = run_autonomous_step(
                self.brain,
                workload=workload,
                size_scale=size_clamped,
                include_gpu=True,
                learn=True,
                lr_scale=bcast.plasticity_gain,
                curiosity_scale=bcast.exploration_gain,
            )
            act_vec = encode_action(step.workload, size_clamped, step.strategy)
            after_probe = sense_body(include_gpu=True)
            gpu_temp_delta = (
                (after_probe.gpu_temp_c - before.gpu_temp_c) / 20.0
                if (after_probe.gpu_temp_c > 0 and before.gpu_temp_c > 0)
                else 0.0
            )
            probe_outcome_unified = np.array(
                [
                    float(math.log1p(max(0.0, step.execution.duration_ms))),
                    float(max(-1.0, min(1.0, (after_probe.ram_pct - before.ram_pct) / 100.0))),
                    float(max(-1.0, min(1.0, after_probe.strain - before.strain))),
                    float(max(-1.0, min(1.0, gpu_temp_delta))),
                ],
                dtype=np.float32,
            )
            hippo_raw = np.concatenate(
                [
                    before.to_vector(),
                    act_vec,
                    np.array([0.0, 1.0], dtype=np.float32),
                    organ_slots_before_probe,
                    np.zeros(DEFAULT_RAW_DIM - BODY_DIM - len(act_vec) - 2 - len(organ_slots_before_probe), dtype=np.float32),
                ],
                axis=0,
            )
            h_rep = self.memory_brain.observe_transition(
                trace_id=f"probe-{int(time.time() * 1000)}-{self.memory_brain.total_updates}",
                raw_vec=hippo_raw,
                z_body=z_body_before,
                actual_outcome=probe_outcome_unified,
                metadata={"kind": f"probe:{step.workload}:{step.strategy}"},
                train_steps=1,
                z_encoder=self._body_latent_from_vec_locked,
                precision_scale=bcast.precision_gain,
            )
            self._last_hippo_entropy = float(h_rep.entropy)
            self._last_hippo_corr_norm = float(h_rep.correction_norm)
            pre_rmse = math.sqrt(max(0.0, float(step.learn_step.raw_mse)))
            if self._prev_motor_feedback is not None:
                prev_st, prev_samp, prev_applied = self._prev_motor_feedback
                self.neuromodulator.observe_organ_feedback(
                    organ="motor",
                    state=prev_st,
                    sampled=prev_samp,
                    applied_gain=prev_applied,
                    next_pre_rmse=pre_rmse,
                )
            self._prev_motor_feedback = (
                nm_state,
                sampled_bc,
                float(step.learn_step.applied_lr_scale),
            )
            self.neuromodulator.observe_organ_feedback(
                organ="hippocampus",
                state=nm_state,
                sampled=sampled_bc,
                applied_gain=float(bcast.precision_gain),
                hippo_pre_loss_base=float(h_rep.loss_base),
                hippo_pre_loss_mem=float(h_rep.loss_mem),
            )
            self._refresh_cached_nm_snapshot_locked()
            self._unsaved += 1
            self._flush_locked(include_gpu=True)
            return {
                "workload": step.workload,
                "size_scale": size_clamped,
                "strategy_chosen": step.strategy,
                "strategies_considered": list(STRATEGIES),
                "duration_ms": round(step.execution.duration_ms, 2),
                "predicted_ms": round(math.expm1(max(0.0, step.learn_step.prediction.predicted_log_ms)), 2),
                "surprise": round(step.learn_step.surprise, 3),
                "consolidation_pressure": round(step.learn_step.physiology.consolidation_pressure, 3),
                "body_shift_felt": step.learn_step.physiology.body_shift_felt,
                "motor_updates": step.learn_step.physiology.total_updates,
                "hippocampus_updates": self.memory_brain.total_updates,
            }

    def rank_memory_candidates(
        self,
        query_vec: np.ndarray,
        candidates: list[tuple[str, np.ndarray, float]],
    ) -> list[tuple[str, float]]:
        """Score candidate memories using Maez's live body state z_body + learned Plastic Hippocampus."""
        with self._lock:
            z_body = self._body_latent_locked(self._latest_snap)
            return self.memory_brain.rank_external_candidates(query_vec, z_body, candidates)

    def rank_memory_candidates_nonblocking(
        self,
        query_vec: np.ndarray,
        candidates: list[tuple[str, np.ndarray, float]],
        *,
        cached_body: bool = False,
    ) -> list[tuple[str, float]] | None:
        """Non-blocking Hippocampus scoring for hot-path memory recall.

        If the background training/consolidation worker currently holds `_lock`,
        returns `None` immediately (<1 ms) so live chat and reasoning prompts
        never stall waiting on plastic weight updates.
        """
        if not candidates:
            return []
        if not self._lock.acquire(blocking=False):
            return None
        try:
            # Passive chat must not run Motor.predict() or change its train/eval mode.
            z_body = (self._cached_nm_snapshot.get("z_body") if cached_body
                      else self._body_latent_locked(self._latest_snap))
            if z_body is None:
                return None
            return self.memory_brain.rank_external_candidates(query_vec, z_body, candidates)
        finally:
            self._lock.release()

    def _organ_gap(self):
        ph = self.brain.physiology
        cph = self.cortex_brain.physiology
        return detect_stubborn_gap(
            motor_ema_surprise=self._sustained_surprise(self.brain),
            cortex_ema_surprise=self._sustained_surprise(self.cortex_brain),
            total_consolidations=ph.total_consolidations + cph.total_consolidations,
            total_updates=ph.total_updates + cph.total_updates,
        )

    def organ_trial(
        self,
        *,
        name: str,
        path: str,
        extract: str = "key_value",
        key: str = "",
        field_index: int = 1,
        mode: str = "rate",
        scale: float = 1.0,
        n_samples: int = 32,
        workload: str = "hash_scan",
    ) -> dict:
        """Judge a declarative read-only Linux telemetry sensor against Maez's actual
        Motor Brain prediction residuals using held-out A/B + time-index + 19-placebo rank test."""
        import re as _re

        clean_name = _re.sub(r"[^a-z0-9_]+", "_", str(name or "").strip().lower()).strip("_")
        if not _re.fullmatch(r"^[a-z][a-z0-9_]{1,47}$", clean_name):
            return {
                "name": str(name or ""),
                "kept": False,
                "status": "rejected",
                "reason": "invalid_organ_name",
                "compute_ms": 0.0,
            }
        spec = SensorSpec(
            path=str(path or ""),
            extract=str(extract or "key_value"),
            key=str(key or ""),
            field_index=int(field_index),
            mode=str(mode or "rate"),
            scale=float(scale),
        )
        ok_spec, spec_reason = validate_sensor_spec(spec)
        if not ok_spec:
            return {
                "name": clean_name,
                "kept": False,
                "status": "rejected",
                "reason": f"spec_rejected:{spec_reason}",
                "compute_ms": 0.0,
            }

        probe = self.organ_forge.read_sensor(spec)
        if not probe.ok:
            return {
                "name": clean_name,
                "kept": False,
                "status": "rejected",
                "reason": f"sensor_read_failed:{probe.error}",
                "compute_ms": round(probe.compute_ms, 4),
            }

        samples = max(32, min(48, int(n_samples)))
        wl = workload if workload in WORKLOADS else WORKLOADS[0]
        base_rows = []
        cand_vals = []
        residual_targets = []
        compute_times = [probe.compute_ms]

        for idx in range(samples):
            snap_b = sense_body(include_gpu=False)
            pr = self.organ_forge.read_sensor(spec)
            if not pr.ok:
                return {
                    "name": clean_name,
                    "kept": False,
                    "status": "rejected",
                    "reason": f"sensor_flaky:{pr.error}",
                    "compute_ms": round(float(np.mean(compute_times)), 4),
                }
            compute_times.append(pr.compute_ms)
            w_scale = 0.05 + 0.08 * ((idx % 3) / 2.0)
            strat = STRATEGIES[idx % len(STRATEGIES)]
            act_v = encode_action(wl, w_scale, strat)
            b_vec = snap_b.to_vector()
            with self._lock:
                pred_log_ms = float(self.brain.predict(b_vec, act_v).predicted_log_ms)
            ex = execute_workload(workload=wl, size_scale=w_scale, strategy=strat)
            actual_log_ms = float(math.log1p(max(0.0, ex.duration_ms)))
            # Omit noisy cpu_pct (index 0) from base features; target actual Motor Brain residual!
            base_rows.append(np.concatenate([b_vec[1:], act_v], axis=0))
            cand_vals.append(pr.value)
            residual_targets.append(actual_log_ms - pred_log_ms)

        with self._lock, self._file_lock():
            gap = self._organ_gap()
            verdict = self.organ_forge.evaluate_and_register(
                name=clean_name,
                spec=spec,
                base_features=np.asarray(base_rows, dtype=np.float32),
                candidate_values=np.asarray(cand_vals, dtype=np.float32),
                outcomes=np.asarray(residual_targets, dtype=np.float32),
                origin="maez_residual_gap" if gap is not None else "self_initiated_probe",
                gap_id=gap.gap_id if gap is not None else "",
                compute_ms=float(np.mean(compute_times)),
            )
            self._flush_locked(include_gpu=False)
        return {
            "name": verdict.name,
            "kept": verdict.kept,
            "status": verdict.status,
            "slot": verdict.slot,
            "origin": verdict.origin,
            "gap_id": verdict.gap_id,
            "incumbent_rmse": verdict.incumbent_rmse,
            "time_baseline_rmse": verdict.time_baseline_rmse,
            "candidate_rmse": verdict.candidate_rmse,
            "placebo_median_rmse": verdict.placebo_median_rmse,
            "placebo_rank": verdict.placebo_rank,
            "rel_gain_vs_incumbent": verdict.rel_gain_vs_incumbent,
            "rel_gain_vs_time": verdict.rel_gain_vs_time,
            "rel_gain_vs_placebo": verdict.rel_gain_vs_placebo,
            "compute_ms": verdict.compute_ms,
            "reason": verdict.reason,
        }

    def format_body_feel(self) -> str:
        """Concise non-prescriptive physiological feel for Qwen's context."""
        s = self.physiology_snapshot()
        mst = self.memory_brain.snapshot_stats()
        fstats = self.organ_forge.summary_stats()
        gap = detect_stubborn_gap(
            motor_ema_surprise=self._sustained_surprise(self.brain),
            cortex_ema_surprise=self._sustained_surprise(self.cortex_brain),
            total_consolidations=self.brain.total_consolidations + self.cortex_brain.total_consolidations,
            total_updates=s["motor_updates"] + s["cortex_updates"],
        )
        a = self._allocation
        regulation = "" if self._regulation_mode == "inactive" else (
            f" Regulation ({self._regulation_mode}) targets: cycle {a.target_cycle_s:.1f}s, "
            f"Workshop pool {a.workshop_cpu_quota_pct/100:.2f}/{WORKSHOP_CORES} cores, quiet probe duty {a.background_duty:.2f}, "
            f"poll {a.bus_poll_s:.1f}s, PyTorch intra-op threads {a.plastic_torch_threads}/{THREAD_CAP} "
            f"(observed {self._worker_threads or 'unknown'})."
        )
        gap_note = f" | STUBBORN RESIDUAL GAP ({gap.organ_target}, sustained_surprise={gap.sustained_surprise:.2f})" if gap else ""
        return (
            f"Plastic body-brain ({s['motor_updates']} motor + {s['cortex_updates']} cortex + "
            f"{mst['total_updates']} hippocampus weight updates, "
            f"{self.brain.total_consolidations + self.cortex_brain.total_consolidations + mst['total_consolidations']} consolidations, "
            f"{fstats['active_count']} self-grown senses, 16-D latent bus active): "
            f"surprise={s['surprise']:.2f}, curiosity={s['curiosity_pressure']:.2f}, "
            f"consolidation pressure={s['consolidation_pressure']:.2f}, "
            f"gpu={s['gpu_temp_c']:.0f}C{gap_note}.{regulation}"
        )


def organ_forge_status() -> dict:
    """Observe existing state without starting a worker or sampling a sensor."""
    with _LIVE_LOCK:
        live = _LIVE_ORGAN
    if live is None:
        return _forge_snapshot(DEFAULT_STATE_DIR / "organs", gap=None, gap_available=False)
    with live._lock:
        return _forge_snapshot(live.organ_forge.organs_dir, gap=live._organ_gap(), gap_available=True)


def _forge_snapshot(directory: Path, *, gap, gap_available: bool) -> dict:
    organs = OrganForge.read_registry(directory / "registry.json")["organs"]
    active = {k: v["slot"] for k, v in organs.items() if v["status"] == "active"}
    dormant = [k for k, v in organs.items() if v["status"] == "dormant"]
    trials = []
    try:
        with (directory / "trials.jsonl").open("rb") as ledger:
            size = ledger.seek(0, os.SEEK_END)
            ledger.seek(max(0, size - 16384))
            if ledger.tell():
                ledger.readline()
            for line in ledger.read().splitlines()[-3:]:
                row = json.loads(line)
                if (not valid_organ_name(row["name"]) or row["status"] not in ("active", "rejected", "dormant")
                        or type(row["placebo_rank"]) is not int or not 1 <= row["placebo_rank"] <= 20
                        or type(row["evaluated_at"]) not in (int, float)):
                    raise ValueError("invalid organ trial")
                trials.append({k: row[k] for k in ("name", "status", "placebo_rank", "evaluated_at")})
    except FileNotFoundError:
        pass
    return dict(operation="status", active_slots=active, dormant=dormant,
                recent_trials=trials, gap_available=gap_available,
                stubborn_gap=asdict(gap) if gap else None)


def get_live_plastic_organ(state_dir: Path | str = DEFAULT_STATE_DIR) -> LivePlasticOrgan:
    global _LIVE_ORGAN
    with _LIVE_LOCK:
        if _LIVE_ORGAN is None or _LIVE_ORGAN.state_dir != Path(state_dir):
            bound_plastic_threads()
            _LIVE_ORGAN = LivePlasticOrgan(state_dir=state_dir, start_worker=True)
        return _LIVE_ORGAN
