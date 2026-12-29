"""Predictive state learned only from a chronology of opaque interventions.

Littman, Sutton & Singh, Predictive Representations of State (NeurIPS 2001).
The action-only operators here assume deterministic dynamics. A row is the
distribution of effects of tests *after* a history, never a label for that history.
"""

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
from itertools import pairwise
import json
import math
import operator
import os
from pathlib import Path
import tempfile

import numpy as np


def _anchors(rows):
    """Determine rank once, then pivot actual histories in the left singular space."""
    u, s, _ = np.linalg.svd(rows, full_matrices=False)
    tol = max(rows.shape) * np.finfo(rows.dtype).eps * s[0]
    rank = int(np.count_nonzero(s > tol))
    remaining = u[:, :rank].copy()
    pivots = []
    for _ in range(rank):
        i = int(np.argmax(np.linalg.norm(remaining, axis=1)))
        pivot = remaining[i] / np.linalg.norm(remaining[i])
        remaining -= np.outer(remaining @ pivot, pivot)
        pivots.append(i)
    return rows[pivots]


def _hinges(table):
    """Only compare a shared intervention after otherwise identical histories."""
    found = set()
    for h, row in table.items():
        for i, (a, b) in enumerate(pairwise(h)):
            if a >= b:
                continue
            other = table.get(h[:i] + (b, a) + h[i + 2 :], {})
            if any(not np.array_equal(row[u], other[u]) for u in row.keys() & other.keys()):
                found.add((a, b))
    return sorted(found)


def _brier(dist, actual):
    return sum((p - (y == actual)) ** 2 for y, p in dist.items()) + (actual not in dist)


class PlacentaMind:
    """One append-only observation history, with an independently replaceable fit."""

    def __init__(self, n_actions: int, *, seed: int = 0):
        if isinstance(n_actions, bool) or operator.index(n_actions) < 1:
            raise ValueError("expected a positive number of actions")
        self.n_actions = operator.index(n_actions)
        self.seed = int(seed)
        self._episodes = []
        self._regime = 0
        self._reset_fit()

    def _reset_fit(self):
        self._tests = []
        self._hinges = []
        self._outcomes = []
        self.train_brier = None
        self.A = np.empty((0, 0))
        self.A_pinv = np.empty((0, 0))
        self.z_0 = np.empty(0)
        self.T = np.empty((self.n_actions, 0, 0))
        self.W = np.empty((self.n_actions, 0, 0))

    @property
    def regime_id(self):
        return self._regime

    @property
    def episodes(self):
        return deepcopy(self._episodes)

    @property
    def anchor_count(self):
        return len(self.A)

    @property
    def state_dim(self):
        return len(self.z_0)

    @property
    def hinge_pairs(self):
        return self._hinges.copy()

    @property
    def discovered_test_actions(self):
        return self._tests.copy()

    def begin_new_regime(self) -> int:
        self._regime += 1
        self._reset_fit()
        return self._regime

    def _action(self, a):
        if isinstance(a, (bool, np.bool_)) or not 0 <= operator.index(a) < self.n_actions:
            raise ValueError("action outside alphabet")
        return operator.index(a)

    def record_probe(self, prefix: tuple[int, ...], probe_action: int, outcome_id: str) -> dict:
        if not isinstance(outcome_id, str):
            raise TypeError("outcome_id must be an opaque string")
        h = tuple(map(self._action, prefix))
        a = self._action(probe_action)
        pred = score = None
        contradicted = False
        if self.state_dim:
            pred = self.predict_outcome(h, a)
            score = _brier(pred, outcome_id)
            # Specified calibration gate, independent of alphabet or latent dimension.
            contradicted = pred.get(outcome_id, 0.0) < max(pred.values()) and score > max(
                1e-6, 4.0 * self.train_brier
            )
        self._episodes.append(
            dict(
                episode_index=len(self._episodes),
                regime_id=self._regime,
                prefix=list(h),
                action=a,
                outcome_id=outcome_id,
                brier_surprise=score,
                contradicted=contradicted,
            )
        )
        return dict(
            predicted_dist=pred,
            actual_outcome=outcome_id,
            brier_surprise=score,
            contradicted=contradicted,
        )

    def observe_step(self, history, action, actual_outcome) -> dict:
        if not self.state_dim:
            raise RuntimeError("consolidate this regime before observing a prediction")
        result = self.record_probe(history, action, actual_outcome)
        result["needs_tutor"] = result["contradicted"]
        return result

    def _current(self):
        return (e for e in self._episodes if e["regime_id"] == self._regime)

    def _table(self, outcomes):
        counts = defaultdict(Counter)
        for e in self._current():
            counts[tuple(e["prefix"]), e["action"]][e["outcome_id"]] += 1
        table = defaultdict(dict)
        for (h, a), freq in counts.items():
            total = freq.total()
            table[h][a] = np.array([freq[y] / total for y in outcomes])
        return dict(table)

    def consolidate(self) -> dict:
        outcomes = sorted({e["outcome_id"] for e in self._current()})
        table = self._table(outcomes)
        actions = range(self.n_actions)
        varying = [a for a in actions if len({tuple(r[a]) for r in table.values() if a in r}) > 1]
        # If all effects are constant, the common fingerprint still spans a state.
        tests = varying or list(actions)
        histories = [h for h, row in table.items() if row.keys() >= set(tests)]
        if () not in histories:
            raise ValueError("a complete empty-history fingerprint is required")
        rows = np.stack([np.concatenate([table[h][a] for a in tests]) for h in histories])
        anchors = _anchors(rows)
        inverse = np.linalg.pinv(anchors, rcond=max(anchors.shape) * np.finfo(float).eps)
        states = dict(zip(histories, rows @ inverse, strict=True))
        operators, readouts, ranks, fallback = [], [], [], []
        residual = 0.0
        for a in actions:
            measured = [h for h in histories if a in table[h]]
            if not measured:
                raise ValueError(f"no observed readout for action {a} on a complete history")
            w = np.linalg.lstsq(
                [states[h] for h in measured], [table[h][a] for h in measured], rcond=None
            )[0]
            readouts.append(w)
            paired = [h for h in histories if h + (a,) in states]
            if paired:
                x = np.stack([states[h] for h in paired])
                y = np.stack([states[h + (a,)] for h in paired])
                t, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
                residual = max(residual, float(np.max(np.abs(x @ t - y))))
            else:
                fallback.append(a)
                t, rank = np.eye(len(anchors)), 0
            operators.append(t)
            ranks.append(int(rank))

        self._outcomes, self._tests, self._hinges = outcomes, tests, _hinges(table)
        self.A, self.A_pinv, self.z_0 = anchors, inverse, states[()].copy()
        self.T, self.W = np.stack(operators), np.stack(readouts)
        # Measure complete rollouts, including transition and readout error.
        self.train_brier = float(
            np.mean(
                [
                    _brier(self.predict_outcome(e["prefix"], e["action"]), e["outcome_id"])
                    for e in self._current()
                ]
            )
        )
        return dict(
            regime_id=self.regime_id,
            n_anchors=self.anchor_count,
            state_dim=self.state_dim,
            n_tests=len(tests),
            hinge_pairs_found=len(self._hinges),
            train_brier=self.train_brier,
            fit_residual=residual,
            transition_ranks=ranks,
            identity_fallback_actions=fallback,
        )

    def refine_transition(self, prefix, action):
        """Optional online normalized delta on two measured rows in the frozen basis.

        Never train on an invented successor or implicitly change a sealed evaluation.
        """
        h, a = tuple(map(self._action, prefix)), self._action(action)
        if not self.state_dim or any(
            e["outcome_id"] not in self._outcomes for e in self._current()
        ):
            raise ValueError("consolidate the current outcome alphabet first")
        table = self._table(self._outcomes)
        x, y = table.get(h, {}), table.get(h + (a,), {})
        if not set(self._tests) <= x.keys() & y.keys():
            raise ValueError("transition needs two complete measured fingerprints")
        z, successor = (np.concatenate([r[u] for u in self._tests]) @ self.A_pinv for r in (x, y))
        denom = z @ z
        if denom:
            self.T[a] += np.outer(z, successor - z @ self.T[a]) / denom

    def _roll(self, history):
        if not self.state_dim:
            raise RuntimeError("consolidate this regime before predicting")
        z = self.z_0.copy()
        for a in history:
            z = z @ self.T[self._action(a)]
        return z

    def _distribution(self, z, a):
        p = np.maximum(z @ self.W[a], 0.0)
        total = p.sum()
        if not np.isfinite(total):
            raise FloatingPointError("non-finite predictive state")
        if total:
            p /= total
        else:
            p.fill(1 / len(p))
        return dict(zip(self._outcomes, p.tolist(), strict=True))

    def predict_outcome(self, history, action) -> dict[str, float]:
        return self._distribution(self._roll(history), self._action(action))

    def _choose(self, z, target):
        return max(
            ((a, self._distribution(z, a).get(target, 0.0)) for a in range(self.n_actions)),
            key=lambda item: item[1],
        )

    def choose_action_for_outcome(self, history, target_outcome) -> tuple[int, float]:
        return self._choose(self._roll(history), target_outcome)

    def plan_mission(self, start_history, target_outcomes, interleaved_actions) -> dict:
        z = self._roll(start_history)
        goals, between = list(target_outcomes), list(interleaved_actions)
        if len(between) == len(goals) - 1:
            between.append(())
        actions, probs = [], []
        for target, steps in zip(goals, between, strict=True):
            a, p = self._choose(z, target)
            actions.append(a)
            probs.append(p)
            z = z @ self.T[a]
            for step in steps:
                z = z @ self.T[self._action(step)]
        return {"actions": actions, "predicted_probs": probs}

    def plan_lookahead(self, start_history, target_outcomes, interleaved_actions, *, horizon=3):
        """Maximize joint target likelihood over a receding window, without feedback.

        Exhaustive within each window. Equal scores prefer higher earlier
        probabilities, then lower action IDs. Refuse oversized trees up front.
        """
        if isinstance(horizon, (bool, np.bool_)) or operator.index(horizon) < 1:
            raise ValueError("expected a positive integer horizon")
        z = self._roll(start_history)
        goals = list(target_outcomes)
        between = [tuple(map(self._action, steps)) for steps in interleaved_actions]
        if len(between) == len(goals) - 1:
            between.append(())
        if len(between) != len(goals):
            raise ValueError("interleavings must align with targets")
        depth = min(operator.index(horizon), len(goals))
        if depth > 64 or self.n_actions**depth > 100_000:
            raise ValueError("lookahead exceeds depth or candidate limit")

        def advance(state, action, i):
            state = state @ self.T[action]
            for step in between[i]:
                state = state @ self.T[step]
            return state

        def best(state, i, end):
            if i == end:
                return 0.0, (), ()
            winner = None
            for a in range(self.n_actions):
                p = self._distribution(state, a).get(goals[i], 0.0)
                score, probs, path = best(advance(state, a, i), i + 1, end)
                candidate = (score + math.log(p) if p else -math.inf, (p, *probs), (a, *path))
                if winner is None or candidate[:2] > winner[:2]:
                    winner = candidate
            return winner

        actions, probabilities = [], []
        for i in range(len(goals)):
            _, probs, path = best(z, i, min(i + depth, len(goals)))
            actions.append(path[0])
            probabilities.append(probs[0])
            z = advance(z, path[0], i)
        return {"actions": actions, "predicted_probs": probabilities}

    def scramble_operators(self, seed: int = 0):
        """An independent negative control, never a change to the learner."""
        control = deepcopy(self)
        rng = np.random.default_rng(seed)
        rng.shuffle(control.T)
        for matrix in control.T:
            rng.shuffle(matrix)
        return control

    def _snapshot(self):
        # Persist the fit verbatim: pending evidence must not cause a refit on load.
        arrays = {k: v for k, v in vars(self).items() if isinstance(v, np.ndarray)}
        meta = {k: v for k, v in vars(self).items() if k not in arrays}
        raw = json.dumps(meta, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return dict(metadata=np.frombuffer(raw, dtype=np.uint8), **arrays)

    def state_digest(self) -> str:
        digest = hashlib.sha256()
        for key, x in sorted(self._snapshot().items()):
            digest.update(str((key, x.dtype.str, x.shape)).encode())
            digest.update(x.tobytes())
        return digest.hexdigest()

    def save(self, path):
        path = Path(path)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            try:
                np.savez(f, **self._snapshot())
                f.flush()
                os.fsync(f.fileno())
                os.replace(f.name, path)
            finally:
                Path(f.name).unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as data:
            meta = json.loads(data["metadata"].tobytes())
            mind = cls(meta["n_actions"], seed=meta["seed"])
            for key, x in vars(mind).items():
                setattr(mind, key, data[key] if isinstance(x, np.ndarray) else meta[key])
            mind._hinges = list(map(tuple, mind._hinges))
        return mind
