"""A controlled hidden Markov model learned from one uninterrupted action stream.

The spectral view (Boots, Siddiqi & Gordon, arXiv:0912.2385) only seeds EM.
Operators are nonnegative: the current state emits, then an action-conditioned
transition incorporates any unobserved motion. This factorization is a modelling
assumption, not an identification of the physical cause of each surprise.

The separate changepoint test uses universal inference (arXiv:1912.11436).
Its anytime guarantee requires fresh nonoverlapping trials with a common
conditional Bernoulli law, including the randomization of the first action.
It does not apply to the adaptive training windows or unlimited test restarts.
"""

from collections.abc import Sequence
from copy import deepcopy
import hashlib
import json
import math
import operator
import os
from pathlib import Path
import tempfile

import numpy as np

# Computational budgets only. Neither is a hypothesis about the environment.
_EM_PASSES = 12
_LOOKAHEAD = 4
_LOG_LOSS_FLOOR = 1e-12  # Reporting convention only, never added to the belief.


def _normalize(x):
    return x / x.sum(axis=-1, keepdims=True)


def _operators(emissions, transitions):
    return emissions.transpose(0, 2, 1)[..., None] * transitions[:, None]


def _sufficient_counts(matrices):
    """Scaled forward-backward via a balanced product tree, no history cuts.

    Each parent is L @ R up to scale. Its outside message G gives children's
    messages G @ R.T and L.T @ G. Local normalizers cancel in the posterior.
    """
    layers = []
    root = matrices
    while len(root) > 1:
        layers.append(root)
        pairs = len(root) // 2
        product = root[: 2 * pairs : 2] @ root[1::2]
        product /= product.sum(axis=(1, 2), keepdims=True)
        root = np.concatenate((product, root[-1:])) if len(root) % 2 else product
    # Uniform initial belief and marginalization over the terminal state.
    outside = np.ones_like(root)
    for children in reversed(layers):
        pairs = len(children) // 2
        parents = outside
        parent = parents[:pairs]
        outside = np.empty_like(children)
        outside[: 2 * pairs : 2] = parent @ children[1::2].swapaxes(-1, -2)
        outside[1::2] = children[: 2 * pairs : 2].swapaxes(-1, -2) @ parent
        if len(children) % 2:
            outside[-1] = parents[-1]
        outside /= outside.sum(axis=(1, 2), keepdims=True)
    joint = outside * matrices
    return joint / joint.sum(axis=(1, 2), keepdims=True)


def _fit(O, a, y, iterations):
    """Baum-Welch with one total Dirichlet pseudocount per conditional row."""
    actions, outcomes, k, _ = O.shape
    symbols = a * outcomes + y
    for _ in range(iterations):
        joint = _sufficient_counts(O[a, y])
        emissions = np.zeros((actions * outcomes, k))
        transitions = np.zeros((actions, k, k))
        np.add.at(emissions, symbols, joint.sum(axis=2))
        np.add.at(transitions, a, joint)
        emissions = emissions.reshape(actions, outcomes, k).transpose(0, 2, 1)
        O = _operators(_normalize(emissions + 1 / outcomes), _normalize(transitions + 1 / k))
    return O


def _windows(a, y):
    repeat = a[:-2] == a[2:]
    return a[1:-1][repeat], y[:-2][repeat], y[2:][repeat]


def _signatures(a, y, actions, outcomes):
    """An empirical transport of recent readings through intervening actions.

    In U,V,U windows estimate where each observed symbol goes under V. Keep
    the last transported response for each action. No symbols have fixed roles.
    Project signatures on the past/future cross-moment's singular directions.
    """
    middle, first, last = _windows(a, y)
    counts = np.zeros((actions, outcomes, outcomes))
    np.add.at(counts, (middle, first, last), 1)
    transport = np.where(counts.sum(axis=-1) > 0, counts.argmax(axis=-1), np.arange(outcomes))
    trace = np.empty((len(a) + 1, actions), dtype=int)
    trace[0] = [np.bincount(y[a == u], minlength=outcomes).argmax() for u in range(actions)]
    for t, (u, o) in enumerate(zip(a, y, strict=True)):
        row = trace[t].copy()
        row[u] = o
        trace[t + 1] = transport[u, row]
    modes, ids, freq = np.unique(trace, axis=0, return_inverse=True, return_counts=True)
    features = np.eye(outcomes)[modes].reshape(len(modes), -1)
    past = features[ids[:-1]]
    future = np.eye(actions * outcomes)[a * outcomes + y]
    cross = (past - past.mean(0)).T @ (future - future.mean(0))
    directions, _, _ = np.linalg.svd(cross, full_matrices=False)
    return modes, freq.argsort()[::-1], features @ directions, ids


def _seeds(a, y, signatures, k, actions, outcomes, rng):
    modes, order, projection, ids = signatures
    # Frequent histories are actual prototypes. Any extra states start diffuse.
    n = min(k, len(order))
    coords = projection[:, :k]
    nearest = ((coords[:, None] - coords[order[:n]]) ** 2).sum(-1).argmin(1)
    nearest[order[:n]] = np.arange(n)
    labels = nearest[ids]
    prototype = np.zeros((actions, k, outcomes))
    prototype[np.arange(actions)[:, None], np.arange(n), modes[order[:n]].T] = 1
    e = np.zeros_like(prototype)
    tr = np.zeros((actions, k, k))
    np.add.at(e, (a, labels[:-1], y), 1)
    np.add.at(tr, (a, labels[:-1], labels[1:]), 1)
    # Give the empirical prototype the same mass as its assigned observations.
    e += prototype * e.sum(-1, keepdims=True)
    yield _operators(_normalize(e + 1 / outcomes), _normalize(tr + 1 / k))
    if k > 1:
        # Independent Dirichlet start, including for under-observed actions.
        yield _operators(
            rng.dirichlet(np.ones(outcomes), (actions, k)), rng.dirichlet(np.ones(k), (actions, k))
        )


def _filter(O, a, y, start=None):
    k = O.shape[-1]
    b = np.full(k, 1 / k) if start is None else start
    loss = 0.0
    for u, o in zip(a, y, strict=True):
        if o < 0:
            loss -= math.log(_LOG_LOSS_FLOOR)
            b = np.full(k, 1 / k)
            continue
        b = b @ O[u, o]
        p = b.sum()
        loss -= math.log(p)
        b /= p
    return b, loss


def _select(a, y, actions, max_states, seed):
    # Even the outcome vocabulary for initialization comes from the fit prefix.
    split = len(a) * 4 // 5
    train = a[:split]
    vocabulary, encoded = np.unique(y[:split], return_inverse=True)
    ids = {o: i for i, o in enumerate(vocabulary)}
    valid = [ids.get(o, -1) for o in y[split:]]
    signatures = _signatures(train, encoded, actions, len(vocabulary))
    rng = np.random.default_rng(seed)
    scores = {}
    best_score = math.inf
    for k in range(1, max_states + 1):
        # Select the start on fitting data only. The tail compares orders.
        best_fit = math.inf
        for start in _seeds(train, encoded, signatures, k, actions, len(vocabulary), rng):
            candidate = _fit(start, train, encoded, _EM_PASSES if k > 1 else 1)
            b, training_loss = _filter(candidate, train, encoded)
            if training_loss < best_fit:
                best_fit, posterior, fit = training_loss, b, candidate
        _, loss = _filter(fit, a[split:], valid, posterior)
        # Structural MDL: self-delimiting order prior 1/(k*(k+1)), then
        # one fit-history index per state. This is not dense-parameter BIC.
        complexity = math.log(k * (k + 1)) + k * math.log(len(train))
        scores[k] = (loss + complexity) / len(valid)
        if scores[k] < best_score:
            best_score = scores[k]
            winner = fit
            heldout = loss / len(valid)
    # Permit symbols encountered only in the validation tail during final refit.
    if len(vocabulary) != y.max() + 1:
        k = winner.shape[-1]
        extended = np.full((actions, y.max() + 1, k, k), 1 / (len(train) * k))
        extended[:, vocabulary] = winner
        winner = extended / extended.sum(axis=(1, 3), keepdims=True)
    return _fit(winner, a, y, _EM_PASSES if winner.shape[-1] > 1 else 1), scores, heldout


def _mission_values(O, b, goals, left, greedy_only):
    """Exact finite-horizon Bellman recursion on unnormalized path masses."""
    actions, outcomes, k, _ = O.shape
    emission = O.sum(-1)
    kernels = O.reshape(-1, k, k)
    alphabet = np.arange(outcomes)

    def values(beliefs, progress, time):
        if time == 1:
            return beliefs @ emission[:, goals[-1]].T
        # One child for every possible action and subsequent observation.
        children = (beliefs @ kernels).transpose(1, 0, 2).reshape(-1, actions, outcomes, k)
        next_pos = progress[:, None] + (goals[progress, None] == alphabet)
        positions = np.broadcast_to(next_pos[:, None], children.shape[:-1])
        done = positions == len(goals)
        live = (~done) & (len(goals) - positions < time)
        result = np.zeros(positions.shape)
        result[done] = children[done].sum(-1)
        if live.any():
            mass, idx = children[live], positions[live]
            future = values(mass, idx, time - 1)
            if greedy_only:
                immediate = np.einsum("nk,ank->na", mass, emission[:, goals[idx]])
                result[live] = future[np.arange(len(idx)), immediate.argmax(-1)]
            else:
                result[live] = future.max(-1)
        return result.sum(-1)

    return values(b[None], np.zeros(1, dtype=int), left)[0]


def _log_e(bits):
    """Jeffreys likelihoods for every prefix and suffix in linear time.

    The prior mass of all still-future changes is exactly 1/n. For each
    fixed Bernoulli null the resulting e-process is bounded by that null's
    likelihood-ratio martingale, including at optional stopping times.
    """
    n = len(bits)

    def prefix(x):
        # Beta(s+1/2,m-s+1/2)/Beta(1/2,1/2) via one-step ratios.
        m = np.arange(n)
        s = np.cumsum(x) - x
        return np.cumsum(np.log((np.where(x, s, m - s) + 0.5) / (m + 1)))

    x = np.asarray(bits)
    before = prefix(x)
    after = prefix(x[::-1])
    tau = np.arange(1, n, dtype=float)
    past = before[:-1] + after[-2::-1] - np.log(tau) - np.log1p(tau)
    mixture = np.logaddexp.reduce(past, initial=before[-1] - math.log(n))
    s = sum(bits)
    null = sum(c * math.log(c / n) for c in (s, n - s) if c)
    return float(mixture - null)


class NoisyPlacentaMind:
    def __init__(self, n_actions: int, *, alpha_law: float = 0.01, seed: int = 0):
        if isinstance(n_actions, (bool, np.bool_)) or operator.index(n_actions) < 1:
            raise ValueError("expected positive action count")
        if not 0 < alpha_law < 1:
            raise ValueError("alpha_law must lie strictly between zero and one")
        self.n_actions = operator.index(n_actions)
        self.alpha_law = float(alpha_law)
        self.seed = operator.index(seed)
        self._regime = 0
        self._episodes = []
        self._bits = []
        self._clear_fit()

    def _clear_fit(self):
        self._O = np.empty((self.n_actions, 0, 0, 0))
        self._belief = np.empty(0)
        self._outcomes = []
        self._diagnostic = None
        self.reset_invariant_monitor()

    @property
    def regime_id(self):
        return self._regime

    @property
    def episodes(self):
        return deepcopy(self._episodes)

    @property
    def O(self):  # noqa: E743
        return self._O.copy()

    @property
    def belief(self):
        return self._belief.copy()

    @property
    def state_dim(self):
        return self._belief.size

    @property
    def outcome_ids(self):
        return self._outcomes.copy()

    @property
    def diagnostic_action(self):
        return self._diagnostic

    def _action(self, a):
        if isinstance(a, (bool, np.bool_)) or not 0 <= operator.index(a) < self.n_actions:
            raise ValueError("invalid action id")
        return operator.index(a)

    def record_step(
        self, action: int, outcome_id: str, *, action_prob: float | None = None
    ) -> dict:
        a = self._action(action)
        if not isinstance(outcome_id, str):
            raise TypeError("expected an opaque string")
        if action_prob is not None:
            action_prob = float(action_prob)
            if not 0 < action_prob <= 1:
                raise ValueError("invalid action probability")
        pred = loss = entropy = None
        if self.state_dim:
            pred = self.predict_outcome(a)
            loss = -math.log(max(pred.get(outcome_id, 0.0), _LOG_LOSS_FLOOR))
            if outcome_id in pred and pred[outcome_id] > 0:
                self._belief = _normalize(
                    self._belief @ self._O[a, self._outcomes.index(outcome_id)]
                )
            else:
                self._belief.fill(1 / self.state_dim)
            p = self._belief[self._belief > 0]
            entropy = float(-p @ np.log(p))
        self._episodes.append(
            dict(
                tick_index=len(self._episodes),
                regime_id=self._regime,
                action=a,
                outcome_id=outcome_id,
                action_prob=action_prob,
                log_loss=loss,
            )
        )
        return dict(predicted_dist=pred, log_loss=loss, belief_entropy=entropy)

    def consolidate(self, *, max_states: int = 8) -> dict:
        data = [e for e in self._episodes if e["regime_id"] == self._regime]
        if len(data) < 2 or operator.index(max_states) < 1:
            raise ValueError("need a fit prefix, validation tail and at least one candidate")
        outcomes = sorted({e["outcome_id"] for e in data})
        lookup = {s: i for i, s in enumerate(outcomes)}
        a = np.array([e["action"] for e in data])
        y = np.array([lookup[e["outcome_id"]] for e in data])
        O, scores, loss = _select(a, y, self.n_actions, max_states, self.seed)
        middle, first, last = _windows(a, y)
        total = np.bincount(middle, minlength=self.n_actions)
        changed = np.bincount(middle[first != last], minlength=self.n_actions)
        rates = (changed + 1) / (total + 2)
        # An untried intervention has a prior, but no evidence. Only when
        # there are no windows at all is every action tied on its prior.
        eligible = np.where(total, rates, -np.inf) if total.any() else rates
        self._diagnostic = int(np.argmax(eligible))
        self._O = O
        self._outcomes = outcomes
        self._belief, _ = _filter(O, a, y)
        self.reset_invariant_monitor()
        return dict(
            regime_id=self.regime_id,
            state_dim=self.state_dim,
            diagnostic_action=self.diagnostic_action,
            heldout_log_loss=loss,
            candidate_scores=scores,
            v_change_rate=float(rates[self._diagnostic]),
        )

    def predict_outcome(self, action: int, *, belief=None) -> dict[str, float]:
        if not self.state_dim:
            raise ValueError("consolidate before prediction")
        a = self._action(action)
        b = self._belief
        if belief is not None:
            b = np.asarray(belief, dtype=float)
            if (
                b.shape != self._belief.shape
                or not np.isfinite(b).all()
                or (b < 0).any()
                or not b.sum()
            ):
                raise ValueError("invalid belief")
            b = _normalize(b)
        return dict(zip(self._outcomes, (b @ self._O[a]).sum(-1).tolist(), strict=True))

    def choose_mission_action(
        self,
        target_outcomes: Sequence[str],
        steps_remaining: int,
        *,
        allow_active_sensing: bool = True,
        random_probe_rng=None,
    ) -> dict:
        """Plan without writing to the stream. Past the lookahead budget,
        expected_value estimates completion of the considered goal prefix.
        Random probes replace the chosen first action only.
        """
        targets = list(target_outcomes)
        left = operator.index(steps_remaining)
        if not targets or left < 1:
            raise ValueError("need at least one target and one step")
        immediate = [self.predict_outcome(a).get(targets[0], 0.0) for a in range(self.n_actions)]
        greedy = int(np.argmax(immediate))
        # Bound the lookahead for longer missions. Four is the experiment's
        # planning horizon, independent of action count and learned order.
        horizon = min(left, _LOOKAHEAD)
        if len(targets) > left or any(y not in self._outcomes for y in targets):
            return dict(action=greedy, is_probe=False, expected_value=0.0)
        goals = np.array([self._outcomes.index(y) for y in targets[:horizon]])
        values = _mission_values(self._O, self._belief, goals, horizon, not allow_active_sensing)
        best = int(values.argmax()) if allow_active_sensing else greedy
        probe = best != greedy
        if probe and random_probe_rng is not None:
            best = int(random_probe_rng.choice(range(self.n_actions)))
        return dict(action=best, is_probe=probe, expected_value=float(values[best]))

    def choose_sensing_action(
        self,
        target_outcomes: Sequence[str],
        sensing_steps_left: int,
        announced_actions: Sequence[int],
        delivery_steps: int,
        *,
        random_probe_rng=None,
    ) -> dict:
        """Choose a probe for eventual delivery, with no credit before delivery.

        With zero probes left, evaluate the first delivery choice after the
        announced actions. Randomization replaces only the returned choice.
        """
        if not self.state_dim:
            raise ValueError("consolidate before sensing")
        probes, steps = operator.index(sensing_steps_left), operator.index(delivery_steps)
        targets = list(target_outcomes)
        if not targets or probes < 0 or steps < 1:
            raise ValueError("need targets, nonnegative sensing and positive delivery steps")
        O = self._O
        actions, outcomes, k, _ = O.shape
        forced = [O[self._action(a)].sum(axis=0) for a in announced_actions]

        def delivery(rows, goals):
            if steps == len(goals):
                # No slack: only the matching outcome can continue. Each
                # column is the success vector of one delivery sequence.
                plans = np.ones((k, 1))
                for goal in reversed(goals):
                    plans = (O[:, goal] @ plans).transpose(1, 0, 2).reshape(k, -1)
                return (plans.T @ rows.T).max(axis=0)
            if steps == 2:
                # One target with one retry. Maximize the retry separately
                # for each miss before summing its contribution to success.
                hit = O[:, goals[0]].sum(-1)
                misses = O[:, np.arange(outcomes) != goals[0]]
                retry = (misses @ hit.T).transpose(0, 1, 3, 2).reshape(-1, k)
                joint = (retry @ rows.T).reshape(actions, outcomes - 1, actions, len(rows))
                return (hit @ rows.T + joint.max(axis=2).sum(axis=1)).max(axis=0)
            return np.array([_mission_values(O, row, goals, steps, False).max() for row in rows])

        def probe_values():
            if len(targets) > steps or any(y not in self._outcomes for y in targets):
                return np.zeros(actions)
            goals = np.array([self._outcomes.index(y) for y in targets])
            # Each row holds joint path mass, including the probability of
            # seeing that sequence. Keep every branch until its next decision.
            rows = self._belief[None]
            kernels = O.transpose(2, 0, 1, 3).reshape(k, -1)
            for _ in range(probes):
                rows = (rows @ kernels).reshape(-1, k)
            for transition in forced:
                rows = rows @ transition

            if not probes:
                return _mission_values(O, rows[0], goals, steps, False)
            # Maximize separately after each observation, then sum over
            # those observations before choosing the preceding action.
            future = delivery(rows, goals)
            for _ in range(probes - 1):
                future = future.reshape(-1, actions, outcomes).sum(axis=-1).max(axis=-1)
            return future.reshape(actions, outcomes).sum(axis=-1)

        values = probe_values()
        best = (
            values.argmax() if random_probe_rng is None else random_probe_rng.choice(range(actions))
        )
        return dict(action=int(best), is_probe=True, expected_value=float(values[best]))

    def reset_invariant_monitor(self):
        self._start = len(self._bits)

    def record_invariant_trial(self, u_action: int, o_first: str, o_last: str) -> dict:
        self._action(u_action)
        if not isinstance(o_first, str) or not isinstance(o_last, str):
            raise TypeError("expected opaque outcomes")
        y = int(o_first != o_last)
        self._bits.append(y)
        bits = self._bits[self._start :]
        log_e = _log_e(bits)
        broken = log_e >= -math.log(self.alpha_law)
        value = math.exp(min(log_e, math.log(np.finfo(float).max)))
        return dict(
            y=y, trial_count=len(bits), e_value=value, law_broken=broken, needs_tutor=broken
        )

    def begin_new_regime(self) -> int:
        self._regime += 1
        self._clear_fit()
        return self._regime

    def _snapshot(self):
        meta = {k: v for k, v in vars(self).items() if k not in ("_O", "_belief")}
        data = json.dumps(meta, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return dict(
            metadata=np.frombuffer(data, dtype=np.uint8), operators=self._O, belief=self._belief
        )

    def state_digest(self) -> str:
        result = hashlib.sha256()
        for key, array in self._snapshot().items():
            result.update(str((key, array.dtype.str, array.shape)).encode())
            result.update(array.tobytes())
        return result.hexdigest()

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
            m = cls(meta["n_actions"], seed=meta["seed"], alpha_law=meta["alpha_law"])
            for key in vars(m):
                if key not in ("_O", "_belief"):
                    setattr(m, key, meta[key])
            m._O = data["operators"]
            m._belief = data["belief"]
        return m
