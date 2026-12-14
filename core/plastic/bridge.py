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
  worker thread (capped at 2 CPU threads, async NVML/nvidia-smi polling).
- Advisory flock + corrupt-checkpoint quarantine: multi-process safe (daemon + CLI).
- Autonomic homeostatic sleep consolidation when pressure saturates (>= 0.85).
"""

from __future__ import annotations

from contextlib import contextmanager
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

from core.plastic.memory_brain import DEFAULT_RAW_DIM, PlasticHippocampus
from core.plastic.motor import STRATEGIES, WORKLOADS, encode_action, execute_workload, run_autonomous_step
from core.plastic.organ_forge import OrganForge, SensorSpec, detect_stubborn_gap, validate_sensor_spec
from core.plastic.senses import BODY_DIM, BodySnapshot, sense_body
from core.plastic.world_model import LATENT_DIM, ConsolidationReport, LearnStep, PlasticBodyBrain

logger = logging.getLogger("maez.plastic")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = Path(os.environ.get("MAEZ_HOME") or REPO_ROOT) / "memory" / "plastic"
AUTONOMIC_CONSOLIDATE_PRESSURE = 0.85
CORTEX_BODY_DIM = BODY_DIM + LATENT_DIM  # 12-D live host/GPU vitals + 16-D z_body latent bus

_LIVE_LOCK = threading.Lock()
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
        self.meta_path = self.state_dir / "live_state.json"
        self.lock_path = self.state_dir / ".plastic.lock"
        self.save_every = max(1, int(save_every))
        self._lock = threading.RLock()
        self._unsaved = 0
        self._loaded_mtime_ns = 0
        self._cortex_loaded_mtime_ns = 0
        self._memory_loaded_mtime_ns = 0
        self._queue: queue.Queue[dict] = queue.Queue(maxsize=256)
        self._worker: threading.Thread | None = None
        self._worker_busy = False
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
        gap = detect_stubborn_gap(
            motor_ema_surprise=self._sustained_surprise(self.brain),
            cortex_ema_surprise=self._sustained_surprise(self.cortex_brain),
            total_consolidations=ph.total_consolidations + cph.total_consolidations,
            total_updates=ph.total_updates + cph.total_updates,
        )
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

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(
                target=self._worker_loop,
                name="maez-plastic-body-brain",
                daemon=True,
            )
            self._worker.start()

    def _worker_loop(self) -> None:
        try:
            torch.set_num_threads(2)
        except Exception:
            pass
        # Prime live GPU vitals immediately in the background (never blocking daemon startup!)
        try:
            snap = sense_body(include_gpu=True)
            with self._lock:
                self._latest_snap = snap
                self._latest_snap_mono = time.monotonic()
        except Exception:
            pass

        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=2.0)
            except queue.Empty:
                # Refresh GPU vitals periodically (~every 5s) + autonomic sleep if saturated
                try:
                    now_m = time.monotonic()
                    if now_m - self._latest_snap_mono >= 5.0:
                        snap = sense_body(include_gpu=True)
                        with self._lock:
                            self._latest_snap = snap
                            self._latest_snap_mono = now_m
                    with self._lock:
                        need_motor_sleep = self.brain.physiology.consolidation_pressure >= AUTONOMIC_CONSOLIDATE_PRESSURE
                        need_cortex_sleep = self.cortex_brain.physiology.consolidation_pressure >= AUTONOMIC_CONSOLIDATE_PRESSURE
                    if need_motor_sleep or need_cortex_sleep:
                        self.consolidate(steps=24)
                except Exception:
                    logger.debug("plastic worker idle tick skipped", exc_info=True)
                continue

            self._worker_busy = True
            try:
                kind = item.get("kind", "action")
                if kind == "quiet_probe":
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
                "telemetry_fresh": age_s < 30.0,
            }

    def enqueue_quiet_probe(self, *, workload: str = "hash_scan", size_scale: float = 0.08) -> bool:
        """Non-blocking submission of a lightweight non-LLM silicon body probe during quiet skips."""
        self._ensure_worker()
        if not self.worker_idle:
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

        with self._lock, self._file_lock():
            self._sync_from_disk_locked()
            # Direct non-English latent coupling: feed motor brain's 16-D z_body straight into cortex_brain & memory_brain!
            z_body = self._body_latent_locked(before)
            coupled_input = np.concatenate([before.to_vector(), z_body], axis=0)
            step = self.cortex_brain.observe_and_learn(coupled_input, action_vec, outcome_vec)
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
            self.memory_brain.observe_transition(
                trace_id=f"act-{int(time.time() * 1000)}-{self.memory_brain.total_updates}",
                raw_vec=hippo_raw,
                z_body=z_body,
                actual_outcome=hippo_outcome,
                metadata={"kind": action_kind, "ok": bool(ok)},
                train_steps=1,
                z_encoder=self._body_latent_from_vec_locked,
            )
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
            self.memory_brain.observe_transition(
                trace_id=f"probe-{int(time.time() * 1000)}-{self.memory_brain.total_updates}",
                raw_vec=hippo_raw,
                z_body=z_body_before,
                actual_outcome=probe_outcome_unified,
                metadata={"kind": f"probe:{step.workload}:{step.strategy}"},
                train_steps=1,
                z_encoder=self._body_latent_from_vec_locked,
            )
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
            ph = self.brain.physiology
            cph = self.cortex_brain.physiology
            gap = detect_stubborn_gap(
                motor_ema_surprise=self._sustained_surprise(self.brain),
                cortex_ema_surprise=self._sustained_surprise(self.cortex_brain),
                total_consolidations=ph.total_consolidations + cph.total_consolidations,
                total_updates=ph.total_updates + cph.total_updates,
            )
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
        shift_note = " | BODY SHIFT FELT (expectations diverging from hardware)" if s["body_shift_felt"] else ""
        gap_note = f" | STUBBORN RESIDUAL GAP ({gap.organ_target}, sustained_surprise={gap.sustained_surprise:.2f})" if gap else ""
        return (
            f"Plastic body-brain ({s['motor_updates']} motor + {s['cortex_updates']} cortex + "
            f"{mst['total_updates']} hippocampus weight updates, "
            f"{self.brain.total_consolidations + self.cortex_brain.total_consolidations + mst['total_consolidations']} consolidations, "
            f"{fstats['active_count']} self-grown senses, 16-D latent bus active): "
            f"surprise={s['surprise']:.2f}, curiosity={s['curiosity_pressure']:.2f}, "
            f"consolidation pressure={s['consolidation_pressure']:.2f}, "
            f"gpu={s['gpu_temp_c']:.0f}C{shift_note}{gap_note}."
        )


def get_live_plastic_organ(state_dir: Path | str = DEFAULT_STATE_DIR) -> LivePlasticOrgan:
    global _LIVE_ORGAN
    with _LIVE_LOCK:
        if _LIVE_ORGAN is None or _LIVE_ORGAN.state_dir != Path(state_dir):
            _LIVE_ORGAN = LivePlasticOrgan(state_dir=state_dir, start_worker=True)
        return _LIVE_ORGAN
