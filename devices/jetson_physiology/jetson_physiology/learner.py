"""Predict before assimilation. Score paired native units only, never pool mW and °C."""

import numpy as np
from .placenta_lifelong_core import LifelongBodyCore
from .wire import CHANNELS


class Learner:
    def __init__(self, core=None):
        self.core = core or LifelongBodyCore(n_channels=len(CHANNELS), n_actions=1)
        self.previous = None
        self.totals = {}

    def summary(self):
        return {
            k: dict(
                n=n,
                learner_mae=model / n,
                persistence_mae=base / n,
                mae_skill=1 - model / base if base else None,
            )
            for k, (n, model, base) in self.totals.items()
        }

    def accumulate(self, scores):
        for k, errors in scores.items():
            n, model, base = self.totals.get(k, (0, 0.0, 0.0))
            self.totals[k] = (n + 1, model + errors["learner"], base + errors["persistence"])

    def step(self, values, u, dt):
        y = np.array([values[k] for k in CHANNELS], dtype=float)
        pred, _ = self.core.predict_next(u, dt)
        scores = {}
        if self.previous is not None:
            for i, k in enumerate(CHANNELS):
                last = self.previous[k]
                if last is not None and np.isfinite(y[i]) and np.isfinite(pred[i]):
                    scores[k] = dict(
                        learner=float(abs(pred[i] - y[i])), persistence=float(abs(last - y[i]))
                    )
        self.accumulate(scores)
        self.core.observe(u, dt, y)
        self.previous = values.copy()
        return scores
