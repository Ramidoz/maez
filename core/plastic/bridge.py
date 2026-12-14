"""Live runtime bridge connecting Maez's Plastic Body-Brain to the daemon & Qwen.

Key engineering properties:
- Stores persistent neural weights under <repo_root>/memory/plastic/ (never in core/,
  and worktree-safe: never writes into another checkout's live memory).
- Non-blocking hot path: live action/daemon observations enqueue to a dedicated
  background worker thread (bounded PyTorch CPU threads) so inference/actions never stall.
- Multi-process safe: advisory flock around load/save + corrupt-checkpoint quarantine
  so a failed load or CLI call can never silently wipe Maez's learned weights.
- True forward model: pairs pre-action body snapshot -> post-action deltas (not identity copy).
- Autonomic homeostatic sleep reflex: if consolidation pressure saturates (>= 0.85)
  when the worker queue is idle, it digests memories automatically (no wall-clock cron!).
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

from core.plastic.motor import STRATEGIES, WORKLOADS, run_autonomous_step
from core.plastic.senses import BodySnapshot, sense_body
from core.plastic.world_model import ConsolidationReport, LearnStep, PlasticBodyBrain

logger = logging.getLogger("maez.plastic")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = Path(os.environ.get("MAEZ_HOME") or REPO_ROOT) / "memory" / "plastic"
AUTONOMIC_CONSOLIDATE_PRESSURE = 0.85

_LIVE_LOCK = threading.Lock()
_LIVE_ORGAN: LivePlasticOrgan | None = None


def live_plastic_active() -> bool:
    """Active in the live Maez daemon/runtime; off in tests & scratch scripts unless opted in."""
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
    # Only auto-engage live persistence when running the real daemon/web/CLI processes
    # (prevents random worktree or audit scripts from mutating live weights unintentionally).
    return any(
        tag in main_file
        for tag in ("maez_daemon.py", "web_interface.py", "telegram", "core/plastic/cli.py")
    )


def _encode_live_action(action_kind: str, size_hint: float) -> np.ndarray:
    """Stable 8-D numerical encoding for arbitrary live Maez actions."""
    digest = hashlib.blake2b(action_kind.encode("utf-8"), digest_size=6).digest()
    hashed = [(b / 255.0) for b in digest]
    size_feat = min(1.5, math.log1p(max(0.0, float(size_hint))) / 14.0)
    is_llm = 1.0 if "reason" in action_kind or "llm" in action_kind or "chat" in action_kind else 0.0
    return np.array([size_feat, is_llm, *hashed], dtype=np.float32)


class LivePlasticOrgan:
    """Thread-safe, multi-process-locked, non-blocking wrapper for Maez's live PlasticBodyBrain."""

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
        self.meta_path = self.state_dir / "live_state.json"
        self.lock_path = self.state_dir / ".plastic.lock"
        self.save_every = max(1, int(save_every))
        self._lock = threading.RLock()
        self._unsaved = 0
        self._loaded_mtime_ns = 0
        self._queue: queue.Queue[dict] = queue.Queue(maxsize=256)
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()

        with self._file_lock():
            self.brain = self._load_or_quarantine_locked()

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

    def _load_or_quarantine_locked(self) -> PlasticBodyBrain:
        if not self.ckpt_path.exists():
            self._loaded_mtime_ns = 0
            return PlasticBodyBrain()
        try:
            st = self.ckpt_path.stat()
            brain = PlasticBodyBrain.load(self.ckpt_path)
            self._loaded_mtime_ns = st.st_mtime_ns
            return brain
        except Exception as exc:
            quarantine = self.ckpt_path.with_name(f"body_brain.pt.corrupt.{int(time.time())}")
            try:
                self.ckpt_path.replace(quarantine)
                logger.warning(
                    "Quarantined unreadable plastic checkpoint to %s (%s); starting fresh",
                    quarantine,
                    exc,
                )
            except OSError:
                logger.warning("Failed to quarantine unreadable plastic checkpoint (%s)", exc)
            self._loaded_mtime_ns = 0
            return PlasticBodyBrain()

    def _sync_from_disk_locked(self) -> None:
        """If another process (e.g. CLI) updated the checkpoint, reload before mutating."""
        if self.ckpt_path.exists():
            mtime = self.ckpt_path.stat().st_mtime_ns
            if mtime > self._loaded_mtime_ns:
                self.brain = self._load_or_quarantine_locked()

    def _flush_locked(self, *, include_gpu: bool = False) -> None:
        self.brain.save(self.ckpt_path)
        self._loaded_mtime_ns = self.ckpt_path.stat().st_mtime_ns
        ph = self.brain.physiology
        snap = sense_body(include_gpu=include_gpu)
        meta = {
            "updated_at": time.time(),
            "total_updates": ph.total_updates,
            "total_consolidations": ph.total_consolidations,
            "body_epoch": ph.body_epoch,
            "surprise": round(ph.surprise, 4),
            "short_error_ema": round(ph.short_error_ema, 4),
            "long_error_ema": round(ph.long_error_ema, 4),
            "curiosity_pressure": round(ph.curiosity_pressure, 4),
            "consolidation_pressure": round(ph.consolidation_pressure, 4),
            "body_shift_felt": ph.body_shift_felt,
            "body": {
                "allowed_cpus": snap.allowed_cpus,
                "cpu_pct": round(snap.cpu_pct, 1),
                "ram_pct": round(snap.ram_pct, 1),
                "gpu_util_pct": round(snap.gpu_util_pct, 1),
                "gpu_vram_used_mb": round(snap.gpu_vram_used_mb, 1),
                "gpu_vram_total_mb": round(snap.gpu_vram_total_mb, 1),
                "gpu_temp_c": round(snap.gpu_temp_c, 1),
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
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=2.0)
            except queue.Empty:
                # Autonomic homeostatic consolidation when idle and sleep pressure saturates
                try:
                    with self._lock:
                        if self.brain.physiology.consolidation_pressure >= AUTONOMIC_CONSOLIDATE_PRESSURE:
                            with self._file_lock():
                                self._sync_from_disk_locked()
                                self.brain.consolidate(steps=24)
                                self._flush_locked(include_gpu=True)
                except Exception:
                    logger.debug("autonomic plastic consolidation skipped", exc_info=True)
                continue

            try:
                self.observe_action(
                    action_kind=item["action_kind"],
                    duration_ms=item["duration_ms"],
                    size_hint=item["size_hint"],
                    ok=item["ok"],
                    body_before=item["body_before"],
                    body_after=item["body_after"],
                    include_gpu=True,
                )
            except Exception:
                logger.debug("async plastic observation skipped", exc_info=True)
            finally:
                self._queue.task_done()

    def enqueue_action(
        self,
        *,
        action_kind: str,
        duration_ms: float,
        size_hint: float = 0.0,
        ok: bool = True,
        body_before: BodySnapshot | None = None,
        body_after: BodySnapshot | None = None,
    ) -> bool:
        """Non-blocking submission for hot daemon/action paths (returns in microseconds)."""
        self._ensure_worker()
        after = body_after or sense_body(include_gpu=False)
        before = body_before or after
        try:
            self._queue.put_nowait(
                {
                    "action_kind": action_kind,
                    "duration_ms": float(duration_ms),
                    "size_hint": float(size_hint),
                    "ok": bool(ok),
                    "body_before": before,
                    "body_after": after,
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
        ok: bool = True,
        body_before: BodySnapshot | None = None,
        body_after: BodySnapshot | None = None,
        include_gpu: bool = False,
        save_now: bool = False,
    ) -> LearnStep:
        """True forward-model update: (body_before, action) -> (log_ms, cpu_delta, ram_delta, strain_delta)."""
        after = body_after or sense_body(include_gpu=include_gpu)
        before = body_before or after
        body_vec = before.to_vector()
        action_vec = _encode_live_action(action_kind, size_hint)
        outcome_vec = np.array(
            [
                float(math.log1p(max(0.0, duration_ms))),
                float(max(-1.0, min(1.0, (after.cpu_pct - before.cpu_pct) / 100.0))),
                float(max(-1.0, min(1.0, (after.ram_pct - before.ram_pct) / 100.0))),
                float(max(-1.0, min(1.0, (after.strain - before.strain) + (0.0 if ok else 0.5)))),
            ],
            dtype=np.float32,
        )

        with self._lock, self._file_lock():
            self._sync_from_disk_locked()
            step = self.brain.observe_and_learn(body_vec, action_vec, outcome_vec)
            self._unsaved += 1
            if save_now or self._unsaved >= self.save_every:
                self._flush_locked(include_gpu=include_gpu)
            return step

    def consolidate(self, *, steps: int = 24) -> ConsolidationReport:
        """Maez-initiated consolidation ("sleep") pass — digests surprising experiences."""
        with self._lock, self._file_lock():
            self._sync_from_disk_locked()
            report = self.brain.consolidate(steps=steps)
            self._flush_locked(include_gpu=True)
            return report

    def probe_body(self, *, workload: str = "hash_scan", size_scale: float = 0.25) -> dict:
        """Let Maez run one reversible sensorimotor body probe and learn from it."""
        if workload not in WORKLOADS:
            workload = WORKLOADS[0]
        with self._lock, self._file_lock():
            self._sync_from_disk_locked()
            step = run_autonomous_step(
                self.brain,
                workload=workload,
                size_scale=size_scale,
                include_gpu=True,
                learn=True,
            )
            self._flush_locked(include_gpu=True)
            return {
                "workload": step.workload,
                "strategy_chosen": step.strategy,
                "strategies_considered": list(STRATEGIES),
                "duration_ms": round(step.execution.duration_ms, 2),
                "predicted_ms": round(math.expm1(max(0.0, step.learn_step.prediction.predicted_log_ms)), 2),
                "surprise": round(step.learn_step.surprise, 3),
                "consolidation_pressure": round(step.learn_step.physiology.consolidation_pressure, 3),
                "body_shift_felt": step.learn_step.physiology.body_shift_felt,
            }

    def format_body_feel(self) -> str:
        """Concise non-prescriptive physiological feel for Qwen's context."""
        with self._lock:
            ph = self.brain.physiology
            shift_note = " | BODY SHIFT FELT (expectations diverging from hardware)" if ph.body_shift_felt else ""
            return (
                f"Plastic body-brain ({ph.total_updates} weight updates, {ph.total_consolidations} consolidations): "
                f"surprise={ph.surprise:.2f}, curiosity={ph.curiosity_pressure:.2f}, "
                f"consolidation pressure={ph.consolidation_pressure:.2f}{shift_note}."
            )


def get_live_plastic_organ(state_dir: Path | str = DEFAULT_STATE_DIR) -> LivePlasticOrgan:
    global _LIVE_ORGAN
    with _LIVE_LOCK:
        if _LIVE_ORGAN is None or _LIVE_ORGAN.state_dir != Path(state_dir):
            _LIVE_ORGAN = LivePlasticOrgan(state_dir=state_dir, start_worker=True)
        return _LIVE_ORGAN
