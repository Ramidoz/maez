"""Plastic Body-Brain: an online-learning PyTorch neural ensemble outside the LLM.

Each ensemble member maps (body_state, action_features) -> a 16-D learned latent
representation (proto-neuralese) -> predicted physical consequences (duration,
resource cost, memory delta, strain) plus calibrated uncertainty.

Learning is driven purely by real-world prediction error (no external human score).
Physiological drives (surprise, curiosity, consolidation pressure, body-shift feel)
emerge organically from live prediction errors and ensemble disagreement — never
from a hardcoded cron schedule.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path
import random

import numpy as np
import torch
from torch import nn

from core.plastic.senses import BODY_DIM, SENSOR_SCHEMA_VERSION

DEFAULT_ACTION_DIM = 8
DEFAULT_OUTCOME_DIM = 4  # [log1p(duration_ms), cpu_cost, mem_delta, strain_delta]
LATENT_DIM = 16


@dataclass(frozen=True)
class Prediction:
    mean: np.ndarray        # [outcome_dim] expected physical outcome
    epistemic: np.ndarray   # [outcome_dim] std across ensemble members (what we don't know yet)
    aleatoric: np.ndarray   # [outcome_dim] learned irreducible noise std
    latent: np.ndarray      # [LATENT_DIM] mean non-English internal body-action vector

    @property
    def uncertainty_scalar(self) -> float:
        return float(np.mean(self.epistemic))

    @property
    def predicted_log_ms(self) -> float:
        return float(self.mean[0])


@dataclass(frozen=True)
class PhysiologyState:
    surprise: float                 # acute normalized prediction error of latest step
    short_error_ema: float          # fast-moving average of prediction error
    long_error_ema: float           # slow baseline prediction error
    curiosity_pressure: float       # [0, 1] drive from epistemic uncertainty
    consolidation_pressure: float   # [0, 1] biological "sleep pressure" from undigested surprises
    body_shift_felt: bool           # True when short error spikes far above learned baseline
    body_epoch: int                 # increments whenever a sustained body shift is detected
    total_updates: int
    total_consolidations: int


@dataclass(frozen=True)
class LearnStep:
    prediction: Prediction
    actual: np.ndarray
    raw_mse: float
    surprise: float
    online_loss: float
    physiology: PhysiologyState
    applied_lr_scale: float = 1.0


@dataclass(frozen=True)
class ConsolidationReport:
    steps: int
    samples_replayed: int
    loss_before: float
    loss_after: float
    pressure_before: float
    pressure_after: float


@dataclass(frozen=True)
class ActionChoice:
    index: int
    score: float
    predictions: list[Prediction]


class _MemberNet(nn.Module):
    """Lightweight residual forward model with a normalized 16-D latent bottleneck."""

    def __init__(self, in_dim: int, hidden_dim: int, latent_dim: int, out_dim: int):
        super().__init__()
        self.stem = nn.Sequential(
            nn.Linear(in_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.SiLU(),
        )
        self.to_latent = nn.Sequential(
            nn.Linear(hidden_dim, latent_dim),
            nn.LayerNorm(latent_dim),
        )
        self.mu_head = nn.Linear(latent_dim, out_dim)
        self.skip_head = nn.Linear(in_dim, out_dim)
        self.logvar_head = nn.Linear(latent_dim, out_dim)

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        h = self.stem(x)
        z = self.to_latent(h)
        mu = self.mu_head(z) + self.skip_head(x)
        logvar = torch.clamp(self.logvar_head(z), min=-4.0, max=2.0)
        return mu, logvar, z


def _action_bucket(action: np.ndarray) -> tuple[int, ...]:
    """Coarse numerical quantization of an action vector to track post-shift familiarity."""
    a = np.asarray(action, dtype=np.float32).ravel()
    return tuple(int(round(float(v) * 4.0)) for v in a)


class PlasticBodyBrain(nn.Module):
    """Continually-learning neural body organ that persists across restarts without text."""

    def __init__(
        self,
        *,
        body_dim: int = BODY_DIM,
        action_dim: int = DEFAULT_ACTION_DIM,
        outcome_dim: int = DEFAULT_OUTCOME_DIM,
        ensemble_size: int = 5,
        hidden_dim: int = 64,
        latent_dim: int = LATENT_DIM,
        lr: float = 5e-3,
        seed: int = 42,
        recent_capacity: int = 512,
        reservoir_capacity: int = 1024,
    ):
        super().__init__()
        torch.manual_seed(seed)
        self.body_dim = body_dim
        self.action_dim = action_dim
        self.outcome_dim = outcome_dim
        self.ensemble_size = ensemble_size
        self.hidden_dim = hidden_dim
        self.latent_dim = latent_dim
        self.lr = lr
        self.seed = seed
        self.sensor_schema_version = SENSOR_SCHEMA_VERSION

        in_dim = body_dim + action_dim
        self.members = nn.ModuleList(
            [_MemberNet(in_dim, hidden_dim, latent_dim, outcome_dim) for _ in range(ensemble_size)]
        )
        self.optimizer = torch.optim.AdamW(self.parameters(), lr=lr, weight_decay=1e-4)

        # Dual episodic replay memory:
        # Each tuple: (x_vec, y_vec, surprise, body_epoch)
        self.recent_capacity = recent_capacity
        self.reservoir_capacity = reservoir_capacity
        self._recent: deque[tuple[np.ndarray, np.ndarray, float, int]] = deque(maxlen=recent_capacity)
        self._reservoir: list[tuple[np.ndarray, np.ndarray, float, int]] = []
        self._rng = random.Random(seed)
        self._np_rng = np.random.default_rng(seed)

        # Physiological state (emergent from prediction errors, zero timers)
        self.total_updates = 0
        self.total_consolidations = 0
        self._body_epoch = 0
        self._epoch_action_counts: dict[tuple[int, ...], int] = {}
        self._last_surprise = 0.0
        self._short_err_ema = 0.35
        self._long_err_ema = 0.35
        self._curiosity_pressure = 0.5
        self._consolidation_pressure = 0.0
        self._body_shift_felt = False
        self._steps_since_shift = 999
        self._consecutive_shocks = 0

    @property
    def physiology(self) -> PhysiologyState:
        return PhysiologyState(
            surprise=float(self._last_surprise),
            short_error_ema=float(self._short_err_ema),
            long_error_ema=float(self._long_err_ema),
            curiosity_pressure=float(self._curiosity_pressure),
            consolidation_pressure=float(self._consolidation_pressure),
            body_shift_felt=bool(self._body_shift_felt),
            body_epoch=int(self._body_epoch),
            total_updates=int(self.total_updates),
            total_consolidations=int(self.total_consolidations),
        )

    def _encode_input(self, body: np.ndarray, action: np.ndarray) -> np.ndarray:
        b = np.asarray(body, dtype=np.float32).reshape(self.body_dim)
        a = np.asarray(action, dtype=np.float32).reshape(self.action_dim)
        return np.nan_to_num(np.concatenate([b, a], axis=0), nan=0.0, posinf=10.0, neginf=-10.0)

    @torch.no_grad()
    def predict(self, body: np.ndarray, action: np.ndarray) -> Prediction:
        self.eval()
        x = torch.from_numpy(self._encode_input(body, action)).unsqueeze(0)
        mus, vars_, zs = [], [], []
        for net in self.members:
            mu, logvar, z = net(x)
            mus.append(mu.squeeze(0).numpy())
            vars_.append(torch.exp(logvar).squeeze(0).numpy())
            zs.append(z.squeeze(0).numpy())
        mus_arr = np.stack(mus, axis=0)      # [K, out_dim]
        vars_arr = np.stack(vars_, axis=0)   # [K, out_dim]
        zs_arr = np.stack(zs, axis=0)        # [K, latent_dim]

        mean = np.mean(mus_arr, axis=0).astype(np.float32)
        epistemic = np.std(mus_arr, axis=0).astype(np.float32)
        aleatoric = np.sqrt(np.mean(vars_arr, axis=0)).astype(np.float32)
        latent = np.mean(zs_arr, axis=0).astype(np.float32)
        return Prediction(mean=mean, epistemic=epistemic, aleatoric=aleatoric, latent=latent)

    def _loss_batch(
        self,
        xs: torch.Tensor,
        ys: torch.Tensor,
        bootstrap_weights: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Decoupled mean MSE + variance NLL (prevents logvar damping of mean learning)."""
        total = torch.tensor(0.0)
        for idx, net in enumerate(self.members):
            mu, logvar, _ = net(xs)
            sq_err = (ys - mu) ** 2
            mean_loss = sq_err.mean(dim=-1)
            # Detach residual when fitting logvar so variance tracks noise cleanly
            # without attenuating gradients into the forward predictor!
            resid_sq = (ys - mu.detach()) ** 2
            var_loss = 0.5 * (torch.exp(-logvar) * resid_sq + logvar).mean(dim=-1)
            per_sample = mean_loss + 0.15 * var_loss
            if bootstrap_weights is not None:
                per_sample = per_sample * bootstrap_weights[:, idx]
            total = total + per_sample.mean()
        return total / self.ensemble_size

    def _store_transition(self, x: np.ndarray, y: np.ndarray, surprise: float) -> None:
        item = (x.copy(), y.copy(), float(surprise), int(self._body_epoch))
        self._recent.append(item)
        if len(self._reservoir) < self.reservoir_capacity:
            self._reservoir.append(item)
        else:
            j = self._rng.randint(0, max(1, self.total_updates))
            if j < self.reservoir_capacity:
                self._reservoir[j] = item

    def _epoch_recent_pool(self) -> list[tuple[np.ndarray, np.ndarray, float, int]]:
        cur = [t for t in self._recent if t[3] == self._body_epoch]
        return cur if cur else list(self._recent)

    def observe_and_learn(
        self,
        body: np.ndarray,
        action: np.ndarray,
        actual_outcome: np.ndarray,
        *,
        replay_batch_size: int = 24,
        lr_scale: float = 1.0,
        max_rel_displacement: float = 0.35,
    ) -> LearnStep:
        """Predict before seeing reality, feel surprise, update neural weights online."""
        pred = self.predict(body, action)
        x_np = self._encode_input(body, action)
        y_np = np.nan_to_num(
            np.asarray(actual_outcome, dtype=np.float32).reshape(self.outcome_dim),
            nan=0.0,
            posinf=20.0,
            neginf=-20.0,
        )

        # 1. Measure acute surprise BEFORE updating weights (scaled against learned baseline + uncertainty)
        err_vec = y_np - pred.mean
        raw_mse = float(np.mean(err_vec**2))
        rmse = math.sqrt(max(raw_mse, 0.0))
        baseline_scale = max(0.18, min(0.8, self._long_err_ema))
        expected_scale = max(baseline_scale, float(np.mean(pred.epistemic + pred.aleatoric)))
        surprise = float(min(15.0, rmse / expected_scale))

        # 2. Update emergent homeostatic physiology
        prev_long = self._long_err_ema
        if self.total_updates < 8:
            self._short_err_ema = rmse
            self._long_err_ema = rmse
        else:
            self._short_err_ema = 0.30 * rmse + 0.70 * self._short_err_ema
            self._long_err_ema = 0.04 * rmse + 0.96 * self._long_err_ema

        self._last_surprise = surprise
        self._curiosity_pressure = float(min(1.0, max(0.0, pred.uncertainty_scalar / 0.5)))

        # Sustained bidirectional body-shift detection (catches both painful slowdowns
        # AND positive hardware upgrades like 4090 -> PRO 6000 where things suddenly run
        # much faster than the old body-model predicted!):
        single_sharp_shock = (
            self.total_updates >= 24
            and surprise > 2.05
            and rmse > max(0.50, prev_long * 2.0)
        )
        acute_shock = (
            self.total_updates >= 16
            and surprise > 1.65
            and rmse > max(0.40, prev_long * 1.65)
        )
        if acute_shock:
            self._consecutive_shocks += 1
        else:
            self._consecutive_shocks = 0

        shock_now = single_sharp_shock or self._consecutive_shocks >= 2
        if shock_now:
            if not self._body_shift_felt and self._steps_since_shift > 8:
                self._body_epoch += 1
                self._epoch_action_counts.clear()
                # Keep the triggering shock step too so the new epoch has both fresh points
                if len(self._recent) >= 1:
                    lx, ly, ls, _ = self._recent[-1]
                    self._recent[-1] = (lx, ly, ls, self._body_epoch)
            self._body_shift_felt = True
            self._steps_since_shift = 0
        else:
            self._steps_since_shift += 1
            if self._steps_since_shift > 10 and self._short_err_ema <= max(0.35, self._long_err_ema * 1.25):
                self._body_shift_felt = False

        # Record familiarity with this action in the current body epoch
        bucket = _action_bucket(action)
        self._epoch_action_counts[bucket] = self._epoch_action_counts.get(bucket, 0) + 1

        # Consolidation ("sleep") pressure builds organically from surprise,
        # barely moves on boring predictable steps.
        if surprise > 0.65:
            delta_p = min(0.18, 0.045 * (surprise - 0.5))
        else:
            delta_p = 0.004
        self._consolidation_pressure = float(min(1.0, self._consolidation_pressure + delta_p))

        # 3. Store transition and perform fast online plastic update
        self._store_transition(x_np, y_np, surprise)

        self.train()
        pool = self._epoch_recent_pool()
        xs_list = [x_np]
        ys_list = [y_np]
        k_rep = min(len(pool), replay_batch_size)
        if k_rep > 0:
            for sx, sy, _, _ in self._rng.sample(pool, k_rep):
                xs_list.append(sx)
                ys_list.append(sy)
        if shock_now or self._body_shift_felt:
            # Extra weight on the fresh post-shift observation so weights rapidly follow reality
            xs_list.extend([x_np, x_np])
            ys_list.extend([y_np, y_np])

        xs_t = torch.from_numpy(np.stack(xs_list, axis=0))
        ys_t = torch.from_numpy(np.stack(ys_list, axis=0))
        boot = torch.from_numpy(
            self._np_rng.exponential(scale=1.0, size=(len(xs_list), self.ensemble_size)).astype(np.float32)
        )

        n_steps = 4 if (shock_now or self._body_shift_felt) else 2
        # Survival-only continuous gain domain [0.1x, 8.0x] protected by real AdamW
        # parameter-displacement & non-finite rollback guard (not a narrow 2.0x wall).
        eff_scale = float(max(0.1, min(8.0, lr_scale if math.isfinite(lr_scale) else 1.0)))
        loss_val = 0.0
        applied_scale = eff_scale

        # Snapshot parameters and AdamW optimizer moments for clean rollback on divergence.
        import copy as _copy

        snap_params = {k: v.detach().clone() for k, v in self.state_dict().items()}
        snap_opt = _copy.deepcopy(self.optimizer.state_dict())
        with torch.no_grad():
            base_norm = math.sqrt(
                sum(float(torch.sum(p.detach() ** 2).item()) for p in self.parameters())
            )

        try:
            for _attempt in range(4):
                for pg in self.optimizer.param_groups:
                    pg["lr"] = self.lr * eff_scale
                step_ok = True
                for _ in range(n_steps):
                    self.optimizer.zero_grad(set_to_none=True)
                    loss = self._loss_batch(xs_t, ys_t, bootstrap_weights=boot)
                    if not bool(torch.isfinite(loss).all()):
                        step_ok = False
                        break
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(self.parameters(), max_norm=3.0)
                    self.optimizer.step()
                    loss_val = float(loss.item())

                if step_ok:
                    with torch.no_grad():
                        all_fin = all(bool(torch.isfinite(p).all()) for p in self.parameters())
                        if not all_fin:
                            step_ok = False
                        else:
                            disp_sq = sum(
                                float(torch.sum((p.detach() - snap_params[k]) ** 2).item())
                                for k, p in self.named_parameters()
                            )
                            rel_disp = math.sqrt(max(0.0, disp_sq)) / (base_norm + 1e-8)
                            if rel_disp > float(max_rel_displacement):
                                step_ok = False

                if step_ok:
                    applied_scale = eff_scale
                    break

                # Restore exact parameters AND AdamW moments/step counters, then halve gain.
                self.load_state_dict(snap_params)
                self.optimizer.load_state_dict(snap_opt)
                eff_scale = max(0.05, eff_scale * 0.5)
                applied_scale = 0.0
                loss_val = float(raw_mse)
        finally:
            for pg in self.optimizer.param_groups:
                pg["lr"] = self.lr

        self.total_updates += 1
        return LearnStep(
            prediction=pred,
            actual=y_np,
            raw_mse=raw_mse,
            surprise=surprise,
            online_loss=loss_val,
            physiology=self.physiology,
            applied_lr_scale=applied_scale,
        )

    def consolidate(self, *, steps: int = 24, batch_size: int = 32) -> ConsolidationReport:
        """Sleep/consolidation organ: replay surprising current-epoch + reservoir memories.

        Invoked when Maez (or its homeostatic policy) decides consolidation pressure is
        worth digesting — never on a hardcoded wall-clock schedule.
        """
        pressure_before = self._consolidation_pressure
        if not self._recent:
            return ConsolidationReport(
                steps=0,
                samples_replayed=0,
                loss_before=0.0,
                loss_after=0.0,
                pressure_before=pressure_before,
                pressure_after=pressure_before,
            )

        epoch_pool = self._epoch_recent_pool()
        cur_reservoir = [t for t in self._reservoir if t[3] == self._body_epoch]
        eval_pool = epoch_pool[-min(len(epoch_pool), 64):]
        if not self._body_shift_felt and cur_reservoir:
            eval_pool = eval_pool + cur_reservoir[:64]

        eval_x = torch.from_numpy(np.stack([t[0] for t in eval_pool], axis=0))
        eval_y = torch.from_numpy(np.stack([t[1] for t in eval_pool], axis=0))

        self.eval()
        with torch.no_grad():
            loss_before = float(self._loss_batch(eval_x, eval_y).item())

        self.train()
        samples_replayed = 0
        for _ in range(max(1, steps)):
            batch = []
            k_recent = min(len(epoch_pool), batch_size if self._body_shift_felt else max(1, batch_size // 2))
            weights = [0.25 + min(5.0, t[2]) for t in epoch_pool]
            if k_recent > 0:
                batch.extend(self._rng.choices(epoch_pool, weights=weights, k=k_recent))
            rem = batch_size - len(batch)
            if rem > 0 and cur_reservoir and not self._body_shift_felt:
                batch.extend(self._rng.choices(cur_reservoir, k=min(len(cur_reservoir), rem)))
            if not batch:
                break
            samples_replayed += len(batch)
            bx = torch.from_numpy(np.stack([t[0] for t in batch], axis=0))
            by = torch.from_numpy(np.stack([t[1] for t in batch], axis=0))
            boot = torch.from_numpy(
                self._np_rng.exponential(scale=1.0, size=(len(batch), self.ensemble_size)).astype(np.float32)
            )
            self.optimizer.zero_grad(set_to_none=True)
            loss = self._loss_batch(bx, by, bootstrap_weights=boot)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.parameters(), max_norm=3.0)
            self.optimizer.step()

        self.eval()
        with torch.no_grad():
            loss_after = float(self._loss_batch(eval_x, eval_y).item())
            pred_mu = torch.stack([net(eval_x)[0] for net in self.members], dim=0).mean(dim=0)
            post_rmse = float(torch.sqrt(torch.mean((eval_y - pred_mu) ** 2)).item())
            self._short_err_ema = 0.5 * post_rmse + 0.5 * self._short_err_ema
            self._long_err_ema = 0.35 * post_rmse + 0.65 * self._long_err_ema

        drain = min(0.85, 0.25 + 0.02 * steps)
        self._consolidation_pressure = float(max(0.0, self._consolidation_pressure * (1.0 - drain)))
        self.total_consolidations += 1

        return ConsolidationReport(
            steps=steps,
            samples_replayed=samples_replayed,
            loss_before=loss_before,
            loss_after=loss_after,
            pressure_before=pressure_before,
            pressure_after=self._consolidation_pressure,
        )

    def select_action(
        self,
        body: np.ndarray,
        candidate_actions: list[np.ndarray],
        *,
        explore_weight: float = 0.45,
        strain_weight: float = 0.30,
        curiosity_scale: float = 1.0,
    ) -> ActionChoice:
        """Autonomous non-linguistic strategy selection (Active Inference / UCB style).

        Chooses actions predicted to be fast & low-strain, while exploring actions
        where the 5 neural ensemble heads disagree OR actions not yet tested since
        the latest felt body shift.
        """
        preds = [self.predict(body, a) for a in candidate_actions]
        c_scale = float(max(0.1, min(8.0, curiosity_scale if math.isfinite(curiosity_scale) else 1.0)))
        eff_explore = explore_weight * c_scale * (2.5 if self._body_shift_felt else 1.0)

        best_idx = 0
        best_score = float("inf")
        for idx, (act, p) in enumerate(zip(candidate_actions, preds, strict=True)):
            expected_cost = float(p.mean[0]) + strain_weight * float(max(0.0, p.mean[3]))
            epistemic_bonus = eff_explore * float(p.epistemic[0] + 0.5 * p.uncertainty_scalar)
            # Novelty bonus in the current body epoch: if a body shift just happened,
            # strategies untested in the new body get an exploration pull!
            novelty_bonus = 0.0
            if explore_weight > 0.0:
                n_seen = self._epoch_action_counts.get(_action_bucket(act), 0)
                novelty_scale = 3.5 if self._body_shift_felt else 0.75
                novelty_bonus = explore_weight * novelty_scale / math.sqrt(1.0 + n_seen)
            score = expected_cost - epistemic_bonus - novelty_bonus
            if score < best_score:
                best_score = score
                best_idx = idx

        return ActionChoice(index=best_idx, score=float(best_score), predictions=preds)

    def save(self, path: Path | str) -> Path:
        """Persist pure numerical neural state (weights + replay + physiology) to disk."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        payload = {
            "version": 2,
            "sensor_schema_version": self.sensor_schema_version,
            "config": {
                "body_dim": self.body_dim,
                "action_dim": self.action_dim,
                "outcome_dim": self.outcome_dim,
                "ensemble_size": self.ensemble_size,
                "hidden_dim": self.hidden_dim,
                "latent_dim": self.latent_dim,
                "lr": self.lr,
                "seed": self.seed,
                "recent_capacity": self.recent_capacity,
                "reservoir_capacity": self.reservoir_capacity,
            },
            "model_state": self.state_dict(),
            "optimizer_state": self.optimizer.state_dict(),
            "recent": list(self._recent),
            "reservoir": list(self._reservoir),
            "epoch_action_counts": list(self._epoch_action_counts.items()),
            "physiology": {
                "total_updates": self.total_updates,
                "total_consolidations": self.total_consolidations,
                "body_epoch": self._body_epoch,
                "last_surprise": self._last_surprise,
                "short_err_ema": self._short_err_ema,
                "long_err_ema": self._long_err_ema,
                "curiosity_pressure": self._curiosity_pressure,
                "consolidation_pressure": self._consolidation_pressure,
                "body_shift_felt": self._body_shift_felt,
                "steps_since_shift": self._steps_since_shift,
            },
        }
        torch.save(payload, tmp)
        tmp.replace(target)
        return target

    @classmethod
    def load(cls, path: Path | str) -> PlasticBodyBrain:
        """Restore neural weights & physiological state in a fresh process (zero text)."""
        payload = torch.load(Path(path), map_location="cpu", weights_only=False)
        cfg = payload["config"]
        brain = cls(**cfg)
        # Missing sensor_schema_version in legacy checkpoints means schema v1.
        brain.sensor_schema_version = int(payload.get("sensor_schema_version", 1))
        brain.load_state_dict(payload["model_state"])
        brain.optimizer.load_state_dict(payload["optimizer_state"])
        brain._recent = deque(payload.get("recent", []), maxlen=brain.recent_capacity)
        brain._reservoir = list(payload.get("reservoir", []))
        brain._epoch_action_counts = {
            tuple(k): int(v) for k, v in payload.get("epoch_action_counts", [])
        }
        ph = payload.get("physiology", {})
        brain.total_updates = int(ph.get("total_updates", 0))
        brain.total_consolidations = int(ph.get("total_consolidations", 0))
        brain._body_epoch = int(ph.get("body_epoch", 0))
        brain._last_surprise = float(ph.get("last_surprise", 0.0))
        brain._short_err_ema = float(ph.get("short_err_ema", 0.25))
        brain._long_err_ema = float(ph.get("long_err_ema", 0.25))
        brain._curiosity_pressure = float(ph.get("curiosity_pressure", 0.5))
        brain._consolidation_pressure = float(ph.get("consolidation_pressure", 0.0))
        brain._body_shift_felt = bool(ph.get("body_shift_felt", False))
        brain._steps_since_shift = int(ph.get("steps_since_shift", 999))
        return brain
