"""Prequential mixtures for irregular, partially observed vector time series.

The caller owns the durable observation journal. The bounded ring is only a
working set. u describes the interval *ending* at y, never future exposure.
Coupling and unexplained activity are predictive, not causal identifications.

References: Roth et al. (arXiv:1703.02428), Arnold, Henzi & Ziegel
(arXiv:2109.11761). Robust updates below are assumed-density approximations.
"""

import hashlib
import json
import math
import operator
import struct

import numpy as np


CONSTANT_AUDIT = {
    "compute": "2048 ring rows, 240 arrivals per refit by default. One shared factor "
    "per regression. Instantaneous response plus three log-spaced time scales, "
    "one chronological holdout quarter up to one cadence, fit span up to "
    "four cadences. One leverage-adjusted solve plus one robust correction "
    "per regression. These limit work, not event admission.",
    "precision": "float64, eps and its square root for degeneracy and relative "
    "roundoff, tiny for likelihood underflow. sqrt(max/2) protects squared "
    "residuals and two-factor tail products. A refit excludes normalized values "
    "outside the range of its squared sums at minimum scale, preserving the raw "
    "ring. Relative time is positive, with finite headroom for quadratic sums. "
    "sqrt(tiny) floors standard deviations before squaring. Raw forecasts saturate "
    "at the finite float64 limits. Format v2, uint64 lengths, SHA-256.",
    "priors": "Seed 0 by default. Equal switch experts at zero, reciprocal workspace, "
    "reciprocal square root workspace and complete mixing. Symmetry between "
    "persistence and intrinsic alternatives, inverse model size for new regressors. "
    "Unit effective observation of ridge shrinkage. Adjacent pairs share leverage "
    "because one anomaly can yield two opposite increments. Median constants are "
    "distribution quantiles. Tail support Cauchy, t4 and Gaussian. Lattice "
    "scale floor is the uniform-bin standard deviation (width / sqrt(12)).",
    "structure": "P/B/A and routine/displacement/forcing triples. Equal mixtures "
    "where unidentified. First signed change defines orientation. One-step lag correlation clipped "
    "to [0, 1] for non-oscillating, non-expansive carry. "
    "Rank-one shared innovations, correlation-squared redundancy, square-root span "
    "as intermediate time scale. Reciprocal square-root memory hazard for "
    "displacements. A single Cauchy pseudo-observation protects even a fitted "
    "Gaussian. Coupling uses chronological block likelihoods with a BIC-like "
    "half-log code cost per estimable exposure direction. At renewal the two "
    "additional hypotheses each pay for a single offset. Level anchors compete "
    "against the previous displacement under Cauchy odds with one prior count.",
    "calibration": "alpha=0.01 is metadata only. KT half-count per repeat/change "
    "outcome. One shared uniform draw per tick preserves alias and permutation "
    "symmetry. Centered spread 6*(rank-1/2)^2-1/2 has zero uniform expectation. "
    "EWMA step 1/workspace_capacity ties recency to the fit budget. Normalize "
    "by accumulated weight so the first score gets no artificial prior mass. "
    "Other numeric literals are indices, identities and analytic factors.",
}

_EPS = np.finfo(float).eps
_TINY = np.finfo(float).tiny
_ROOT = math.sqrt(_EPS)
_SQUARE_LIMIT = math.sqrt(np.finfo(float).max / 2)
_MIN_STD = math.sqrt(_TINY)
_MAGIC = b"LLC\x02"
_DF = (1.0, 4.0, math.inf)
# Median absolute standardized variate at each of the three candidate laws.
_MED = (1.0, 0.7406970841282597, 0.6744897501960817)
_LOG_C = (math.log(math.pi), -math.log(3 / 8), math.log(2 * math.pi) / 2)


def _logp(z, nu):
    """Log density with unit scale, including the Gaussian endpoint."""
    sq = np.minimum(abs(z), _SQUARE_LIMIT) ** 2
    return np.where(
        nu == 1,
        -_LOG_C[0] - np.log1p(sq),
        np.where(nu == 4, -_LOG_C[1] - 2.5 * np.log1p(sq / 4), -_LOG_C[2] - sq / 2),
    )


def _cdf(z, nu):
    z, nu = np.broadcast_arrays(z, nu)
    radius = np.hypot(2.0, z)
    v = abs(z) / radius
    # Compute the smaller t4 tail without subtracting nearly equal numbers.
    small = (4 / (radius * (radius + abs(z)))) ** 2 * (2 + v) / 4
    c = np.where(nu == 1, np.arctan2(1.0, -z) / np.pi, np.where(z < 0, small, 1 - small))
    normal = np.isinf(nu)
    if normal.any():
        x = (-z[normal] / math.sqrt(2)).tolist()
        c[normal] = np.fromiter(map(math.erfc, x), float, count=len(x)) / 2
    return np.clip(c, 0.0, 1.0)


def _mixed_cdf(z, nu, tail):
    cdf = _cdf(z, nu)
    return cdf + tail * (np.arctan2(1.0, -z) / np.pi - cdf)


def _pit(z, nu, width, coin, *, tail=0.0):
    """Rank and bin mass under the same contaminated predictive distribution."""
    left = z - width / 2
    lo = _mixed_cdf(left, nu, tail)
    if not np.any(width):
        return lo, 0.0
    # Use symmetry in the upper tail and the atan difference identity for
    # a rare jump that would otherwise have exactly zero floating-point mass.
    x = -abs(z)
    mass = _cdf(x + width / 2, nu) - _cdf(x - width / 2, nu)
    broad = np.arctan2(width, 1 + left * (z + width / 2)) / np.pi
    mass = np.where(nu == 1, broad, np.maximum(0.0, mass))
    mass += tail * (broad - mass)
    return np.minimum(1.0, lo + coin * mass), mass


def _repeat_pit(rank, lower, upper, direction, p_same, coin):
    """Replace the last atom, conditioning the remaining ordered law on change.

    lower and upper exclude the previous bin. For continuous readings they
    sum to one. Work in the closer tail to avoid subtracting the old atom.
    """
    change = (1 - p_same) / (lower + upper)
    below = change * np.minimum(lower, rank)
    above = 1 - change * np.minimum(upper, 1 - rank)
    repeat = change * lower + p_same * coin
    return np.where(direction == 0, repeat, np.where(direction < 0, below, above))


def _normalize(x, axis=0):
    return x / x.sum(axis=axis, keepdims=True)


def _quality(x):
    return x / np.hypot(1.0, x)


def _average(x, w):
    total = float(w.sum())
    return float(w @ x / total) if total > 0 else math.nan


def _median(x):
    """Column medians, missing sorted last. Empty columns have no evidence."""
    rows = np.sort(x.T, axis=1)
    counts = np.isfinite(rows).sum(1)
    ids = np.arange(len(counts))
    a, b = rows[ids, counts // 2], rows[ids, (counts - 1) // 2]
    with np.errstate(over="ignore"):
        midpoint = (a + b) / 2
    return np.nan_to_num(np.where(np.isinf(midpoint), a / 2 + b / 2, midpoint))


def _relative(raw, origin, unit):
    """A difference can overflow even when the ratio is representable.
    Callers mask unrepresentable coordinates before any reduction.
    """
    with np.errstate(over="ignore", invalid="ignore"):
        diff = raw - origin
        ratio = diff / unit
        if np.isinf(diff).any():
            ratio = np.where(np.isinf(diff), raw / unit - origin / unit, ratio)
    return ratio


def _precision(z, df, contamination):
    inverse = 1 / df
    square = z * z
    precision = (1 + inverse) / (1 + inverse * square)
    return precision + contamination * (2 / (1 + square) - precision)


def _lattice(y, changes):
    """Recognize equally spaced observations using only the fitting prefix."""
    step = np.abs(changes)
    q = np.min(np.where(step > 0, step, np.inf), axis=0)
    seen = np.isfinite(y)
    origin = y[seen.argmax(0), np.arange(y.shape[1])]
    pos = (y - origin) / q
    on_grid = np.abs(pos - np.rint(pos)) <= _ROOT * np.maximum(1.0, abs(pos))
    return np.where(np.isfinite(q) & (on_grid | ~seen).all(0), q, 0.0)


def _scale_fit(err, cut, grid, growth=None):
    """Choose tail by future density, with a robust scale from the fit prefix."""
    past = np.abs(err[:cut])
    median = _median(past)
    fallback = np.sqrt(np.nansum(past**2, axis=0) / np.maximum(1, np.isfinite(past).sum(0)))
    med = np.maximum(np.where(median > 0, median, fallback), _ROOT)
    tail = err[cut:]
    quant = grid > 0
    growth = 1.0 if growth is None else growth[cut:]
    scores = []
    for df, q in zip(_DF, _MED, strict=True):
        scale = np.maximum(med / q, grid / math.sqrt(12))
        z = tail / scale
        if df == 1:
            score = -_LOG_C[0] - np.log1p(z**2)
        elif df == 4:
            score = -_LOG_C[1] - 2.5 * np.log1p(z * z / 4)
        else:
            score = -_LOG_C[2] - z * z / 2
        score -= np.log(scale * growth)
        if quant.any():
            width = (grid / (scale * growth))[..., quant]
            _, mass = _pit(z[:, quant], df, width, 0.0)
            score[:, quant] = np.log(np.maximum(mass, _TINY))
        scores.append(np.nansum(score, axis=0))
    best = np.argmax(scores, axis=0)
    scales = np.maximum(med / np.asarray(_MED)[best], grid / math.sqrt(12))
    return scales, np.asarray(_DF)[best], np.max(scores, axis=0)


def _fit_response(X, y, cut):
    """Bounded-influence ridge on centered exposures. Missing targets contribute
    zero cross moment. Shared Gram amounts to shrinking sparse rows more."""
    center = _median(y[:cut])
    x = X[:cut]
    gram = x.T @ x
    ridge = gram.trace() / cut
    if ridge == 0:
        return np.zeros((len(gram), y.shape[1])), center
    gram.flat[:: len(gram) + 1] += ridge
    err = np.nan_to_num(y[:cut] - center)
    # Estimate support from energy *outside* each adjacent pair. Repeated
    # large responses to rare inputs survive, isolated impulses do not.
    power = err**2
    neighbor = np.zeros_like(power)
    neighbor[1:] = power[:-1]
    np.maximum(neighbor[:-1], power[1:], out=neighbor[:-1])
    share = (power + neighbor) / np.maximum(power.sum(0), _TINY)
    coef = np.linalg.solve(gram, x.T @ ((1 - np.minimum(share, 1.0)) * err))
    residual = y[:cut] - x @ coef
    center = _median(residual)
    residual -= center
    width = np.maximum(_median(abs(residual)) / _MED[1], _ROOT)
    corrected = np.nan_to_num(residual / (1 + (residual / (2 * width)) ** 2))
    coef += np.linalg.solve(gram, x.T @ corrected)
    return coef, _median(y[:cut] - x @ coef)


def _fit_family(X, y, cut, grid, previous, dy, gap):
    """Level with residual carry versus integrated rate. Both score raw arrivals."""
    beta, bias = _fit_response(X, y, cut)
    res = y - (X @ beta + bias)
    lag = np.where(np.isfinite(dy), np.take_along_axis(res, previous, axis=0), np.nan)
    l, r = lag[:cut], res[:cut]
    cross = np.nansum(l * r, axis=0)
    power = np.nansum(l * l, axis=0)
    rho = np.clip(cross / np.maximum(power, _EPS), 0, 1)
    pole = -np.log(np.maximum(rho, _EPS))
    level = res - np.exp(-gap * pole) * lag
    ls, ld, loss = _scale_fit(level, cut, grid)
    speed, drift = _fit_response(X, dy / gap, cut)
    rate = dy - gap * (X @ speed + drift)
    rs, rd, score = _scale_fit(rate / np.sqrt(gap), cut, grid, np.sqrt(gap))
    choose = score >= loss
    return (
        np.where(choose, speed, beta),
        np.where(choose, drift, bias),
        np.where(choose, 0.0, pole),
        choose,
        np.where(choose, rs, ls),
        np.where(choose, rd, ld),
        np.maximum(loss, score),
        np.where(choose, rate, level),
    )


def _factor(errors, scale, groups):
    """One shared direction in robust innovation coordinates, without aliases.
    A vanishing leading excess eigenvalue gives independent predictions."""
    _, ids, inv, count = np.unique(
        groups, return_index=True, return_inverse=True, return_counts=True
    )
    e = np.nan_to_num(errors[:, ids]) / scale[ids]
    e = _quality(e)
    e -= e.mean(0)
    gram = e.T @ e
    norm = np.sqrt(np.maximum(np.diag(gram), _EPS))
    corr = gram / norm[:, None] / norm
    weight = 1 / np.maximum(1.0, (corr * corr).sum(0))
    vals, vec = np.linalg.eigh(corr)
    v = vec[:, -1]
    component = e @ v
    lag = float(component[1:] @ component[:-1]) / max(float(component @ component), _EPS)
    decay = -math.log(max(_EPS, lag))
    load = v * np.sqrt(max(0.0, vals[-1] - 1)) * scale[ids]
    return load[inv], decay, weight[inv], count[inv]


def _positive(x):
    if isinstance(x, bool) or operator.index(x) < 1:
        raise ValueError("expected a positive dimension or budget")
    return int(x)


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate checkpoint field")
    return obj


def _check_types(value, template):
    """Check nested scalar fields, including the distinction between bool and int."""
    if type(value) is not type(template):
        raise ValueError("incorrect checkpoint type")
    if isinstance(template, dict):
        if value.keys() != template.keys():
            raise ValueError("incorrect checkpoint fields")
        for key, field in template.items():
            _check_types(value[key], field)


class LifelongBodyCore:
    """A bounded estimator for a single continuous sequence. No autonomous actions."""

    def __init__(
        self,
        *,
        n_channels: int,
        n_actions: int,
        seed: int = 0,
        workspace_capacity: int = 2048,
        fit_cadence: int = 240,
        alpha: float = 0.01,
    ):
        self.n_channels = _positive(n_channels)
        self.n_actions = _positive(n_actions)
        self.workspace_capacity = _positive(workspace_capacity)
        self.fit_cadence = _positive(fit_cadence)
        if not 0 < alpha < 1:
            raise ValueError("invalid risk budget")
        self.alpha = float(alpha)
        self.seed = int(seed)
        self._rng = np.random.default_rng(seed)
        self.regime = self.ticks = 0
        self._initialize()

    def _initialize(self):
        d, a, w = self.n_channels, self.n_actions, self.workspace_capacity
        self._ring = np.zeros((w, 1 + a + d))
        self._length = 0
        self._period = 0.0
        self._last = np.zeros(d)
        self._first = np.zeros(d)
        self._valid = np.zeros(d, bool)
        self._pairs = np.zeros(d, np.int64)
        self._repeats = np.zeros(d, np.int64)
        self._cal_bias = math.nan
        self._cal_mass = 0.0
        self._age = np.zeros(d)
        self._step = np.zeros(d)
        self._unit = np.ones(d)
        self._origin = np.zeros(d)
        self._group = np.zeros(d, int)
        self._redundancy = np.ones((2, d))
        self._precision_vote = np.ones((2, d)) / d
        self._allocation = np.full(d, 1 / d)
        self._evidence = np.zeros(d, bool)
        self._grid = np.zeros(d)
        self._poles = np.ones(4)
        self._trace = np.zeros((len(self._poles), a))
        self._xbar = np.zeros(self._trace.size)
        self._coef = np.zeros((self._trace.size, d))
        self._bias = np.zeros((2, d))
        self._decay = np.zeros((2, d))
        self._rate = np.zeros((2, d), bool)
        self._residual = np.zeros((2, d))
        self._previous_error = np.zeros((2, d))
        self._shift = np.zeros((2, d))
        self._load = np.zeros((2, d))
        self._latent_decay = np.ones(2)
        self._state = np.zeros(2)
        self._root = np.ones(2)
        self._scale = np.ones((3, d))
        self._nu = np.ones((3, d))
        self._hazards = np.array([0.0, 1 / w, 1 / math.sqrt(w), 1.0])
        self._hazard_mass = np.full((len(self._hazards), d), 1 / len(self._hazards))
        self._prior = np.zeros((3, d))
        self._prior[0] = 1.0
        self._weights = self._prior.copy()
        self._bank = np.broadcast_to(self._prior, (len(self._hazards), 3, d)).copy()
        self._explanations = np.zeros((3, d))
        self._explanations[0] = 1.0
        self._offset = np.zeros(d)
        self._run = np.zeros(d)
        self._tail = np.ones(d)
        self._coupling = np.zeros(d)
        self._supported = np.zeros(d, bool)
        self._summary = dict(
            ticks=self.ticks,
            regime=self.regime,
            channels=d,
            arrived=0,
            coverage=0.0,
            coupling=math.nan,
            self_effect=math.nan,
            coupled_excess=math.nan,
            uncoupled_excess=math.nan,
            innovation=math.nan,
            uncertainty=math.nan,
            cal_bias=self._cal_bias,
            coupled_supported=False,
            uncoupled_supported=False,
        )

    def begin_new_regime(
        self, *, n_channels: int | None = None, n_actions: int | None = None
    ) -> None:
        d = self.n_channels if n_channels is None else _positive(n_channels)
        a = self.n_actions if n_actions is None else _positive(n_actions)
        self.n_channels, self.n_actions = d, a
        self.regime += 1
        self._initialize()

    @property
    def action_weights(self):
        """Action inclusion probability on the most recent prospective block."""
        return self._coupling.copy()

    def snapshot(self) -> dict[str, float | int | bool]:
        return self._summary.copy()

    def _update_bias(self, rank, coin, direction, mask, loc, std, prior, width):
        """Calibrate the pooled forecast, leaving P/B/A skill scores separate.

        Occupancy is estimated from all prior observed pairs, including those
        before a first fit. A gap supplies no extra pairs. Only fitted arrivals
        contribute to the spread measurement, with one vote per affine group.
        """
        if not math.isfinite(self._cal_mass) or (
            self._cal_mass and not math.isfinite(self._cal_bias)
        ):
            self._cal_bias, self._cal_mass = math.nan, 0.0
            return
        if not mask.any():
            return
        # Continuous changes need no bin correction. At a continuous repeat
        # the old rank itself is the entire left tail.
        lower, upper = rank.copy(), 1 - rank
        if self._grid.any():
            last = (loc[0] - loc) / std
            lower = (prior * _mixed_cdf(last - width / 2, self._nu, self._tail)).sum(0)
            upper = (prior * _mixed_cdf(-last - width / 2, self._nu, self._tail)).sum(0)
        p_same = (self._repeats + 0.5) / (self._pairs + 1)
        adjusted = _repeat_pit(rank, lower, upper, direction, p_same, coin)
        score = _average(6 * (adjusted - 0.5) ** 2 - 0.5, self._allocation * mask)
        # Normalized geometric weights on scored ticks only. At tick n the
        # mass is 1-(1-step)**n, tending to one over the working horizon.
        step = 1 / self.workspace_capacity
        mass = self._cal_mass + step * (1 - self._cal_mass)
        old = self._cal_bias if self._cal_mass else 0.0
        bias = old + (score - old) * (step / mass)
        if math.isfinite(bias):
            self._cal_bias, self._cal_mass = bias, mass
        else:
            self._cal_bias, self._cal_mass = math.nan, 0.0

    def _inputs(self, action_u, dt):
        u = np.asarray(action_u, dtype=float)
        dt = float(dt)
        if u.shape != (self.n_actions,) or not np.isfinite(u).all() or not 0 < dt < math.inf:
            raise ValueError("invalid exposure or elapsed time")
        return u, dt

    def _group_update(self, y, seen):
        # Split a lineage only on a witnessed difference after affine alignment.
        # Until distinguishable, identical histories share one vote.
        if self._group.max() == self.n_channels - 1:
            return
        v = _relative(y, self._first, np.where(self._step != 0, self._step, 1.0))
        v = np.where(seen, v.clip(-_SQUARE_LIMIT, _SQUARE_LIMIT), 0.0)
        order = np.lexsort((v, seen, self._group))
        x = v[order]
        split = (
            (np.diff(self._group[order]) != 0)
            | (np.diff(seen[order]) != 0)
            | (np.abs(np.diff(x)) > _ROOT * np.maximum(1.0, np.abs(x[1:])))
        )
        self._group[order] = np.r_[0, np.cumsum(split)]
        count = np.bincount(self._group)[self._group]
        self._precision_vote = self._redundancy / count
        self._allocation = _normalize(self._precision_vote[1])

    def _consolidate(self):
        n = min(self._length, self.workspace_capacity, max(4, 4 * self.fit_cadence))
        if n < 4 or not np.any(self._step):
            return
        rows = self._ring[np.arange(self._length - n, self._length) % self.workspace_capacity]
        dt = rows[:, 0]
        cut = n - n // 4
        period = float(_median(dt[:cut, None])[0])
        limit = _SQUARE_LIMIT * _ROOT / math.sqrt(n)
        self._age *= min(self._period / period, limit)
        self._period = period
        with np.errstate(over="ignore"):
            dt = np.clip(dt / period, _TINY, limit)
        u = rows[:, 1 : 1 + self.n_actions]
        raw = rows[:, 1 + self.n_actions :]
        self._poles = np.r_[
            1 / -math.log(_EPS), np.geomspace(1.0, max(1.0, math.sqrt(dt[:cut].sum())), 3)
        ]
        X = np.empty((n, self._trace.size))
        gap = np.empty_like(raw)
        age = np.zeros(self.n_channels)
        # The ring preserves even an unscorable reading. Exclude it before
        # computing new coordinates, and before resetting the arrival clock.
        raw[abs(_relative(raw, self._origin, self._unit)) > limit] = np.nan
        self._origin = _median(raw[:cut])
        with np.errstate(over="ignore"):
            deviation = abs(raw[:cut] - self._origin)
        mag = _median(np.where(np.isinf(deviation), np.nan, deviation))
        sign = np.sign(self._step)
        old_unit = self._unit
        self._unit = np.where(
            (mag > 0) & (sign != 0), mag * sign, np.where(sign != 0, self._step, 1.0)
        )
        with np.errstate(over="ignore", invalid="ignore"):
            offset = self._offset * (old_unit / self._unit)
        self._offset = np.where(abs(offset) <= limit, offset, 0.0)
        y = _relative(raw, self._origin, self._unit)
        measured = abs(y) <= limit
        self._trace.fill(0.0)
        decay = -np.expm1(-dt[:, None] / self._poles)
        for i in range(n):
            self._trace += decay[i, :, None] * (u[i] - self._trace)
            X[i] = self._trace.ravel()
            # Avoid subtracting two large cumulative clocks after a gap.
            age += dt[i]
            measured[i] &= age >= 1 / limit
            gap[i] = np.where(measured[i], age, 1.0)
            age[measured[i]] = 0.0
        self._xbar = X[:cut].mean(0)
        X -= self._xbar
        y[~measured] = np.nan
        # Index the previous actual arrival for each column. No synthetic
        # observations in the holes, even for alternating availability.
        seen_at = np.maximum.accumulate(np.where(measured, np.arange(n)[:, None], -1), axis=0)
        previous = np.roll(seen_at, 1, axis=0)
        previous[0] = -1
        assess = measured & (previous >= 0)
        diff = np.where(assess, y - np.take_along_axis(y, previous, axis=0), np.nan)
        assess &= abs(diff / gap) <= limit
        diff[~assess] = np.nan
        grid = _lattice(y[:cut], diff[:cut])
        growth = np.sqrt(gap)
        pscale, pnu, pscore = _scale_fit(diff / growth, cut, grid, growth)
        self._scale[0], self._nu[0] = pscale, pnu
        B = _fit_family(np.zeros((n, 0)), y, cut, grid, previous, diff, gap)
        A = _fit_family(X, y, cut, grid, previous, diff, gap)
        self._tail = 1 / (1 + assess[:cut].sum(0))
        latest = np.maximum(seen_at[-1], 0)
        cols = np.arange(self.n_channels)
        for j, fit in enumerate((B, A)):
            coef, bias, pole, rate, scale, nu, _, errors = fit
            self._bias[j], self._decay[j], self._rate[j] = bias, pole, rate
            self._scale[j + 1], self._nu[j + 1] = scale, nu
            load, tau, red, count = _factor(errors[:cut], scale, self._group)
            self._load[j] = load
            self._latent_decay[j] = tau
            self._redundancy[j] = red
            self._precision_vote[j] = red / count
            if j:
                self._coef = coef
                self._allocation = _normalize(red / count)
            response = bias + X @ coef if j else np.broadcast_to(bias, y.shape)
            residual = np.where(np.isfinite(y), y - response, 0.0)
            current = residual[latest, cols]
            prev = residual[np.maximum(0, previous[latest, cols]), cols]
            self._previous_error[j] = current
            self._shift[j] = np.where(rate, 0.0, self._displacement(current, prev, scale))
            # A refit must not bypass the robust last-innovation update.
            innovation = np.nan_to_num(errors[latest, cols]) / scale
            broad = np.log(self._tail) + _logp(innovation, 1)
            total = np.logaddexp(
                broad, np.log(np.maximum(1 - self._tail, _TINY)) + _logp(innovation, nu)
            )
            gain = np.minimum(1.0, _precision(innovation, nu, np.exp(broad - total)))
            self._residual[j] = gain * (current - self._shift[j])
        self._state.fill(0.0)
        self._root.fill(1.0)
        valid = assess[:cut].any(0) & assess[cut:].any(0) & (self._step != 0)
        first = measured[:cut].argmax(0)
        vary = np.zeros(self.n_channels, bool)
        for exposure in u[:cut].T:
            vary |= (measured[:cut] & (exposure[:, None] != exposure[first])).any(0)
        self._supported = valid & vary
        sizes = assess[cut:].sum(0).clip(min=1)
        # Chronological candidate evidence supplies restart priors. Equal
        # treatment of the two intrinsic models. Pay for extra coordinates.
        scores = np.stack((pscore, B[6], A[6])) / sizes
        scores[2] -= math.log1p(self.n_actions)
        scores[2, ~self._supported] = -np.inf
        scores[1, ~valid] = -np.inf
        self._prior = _normalize(np.exp(scores - scores.max(0)))
        new = valid & ~self._evidence
        self._bank[:, :, new] = self._prior[:, new]
        self._weights[:, new] = self._prior[:, new]
        # A transient surprise can change the best *current* forecast
        # instantly. Estimate coupling over the held-out block instead.
        # Replace, never multiply evidence across overlapping windows.
        evidence = np.stack((pscore, B[6], A[6]))
        rank = np.linalg.matrix_rank(u[:cut] - u[0])
        evidence[2] -= rank * np.log1p(sizes) / 2
        self._coupling = _normalize(np.exp(evidence - evidence.max(0)))[2] * self._supported
        self._evidence |= valid
        self._grid = np.where(valid, grid, 0.0)

    def _displacement(self, error, previous, scale):
        # One observation started the competing anchor, the next one scores it.
        # Integrate the displaced and original locations by their relative odds.
        # Compute the same odds after cancelling a common scale.
        norm = np.maximum(np.maximum(abs(previous), abs(error)), np.hypot(1.0, scale))
        delta = error / norm - previous / norm
        width2 = (np.hypot(1.0, scale) / norm) ** 2
        shifted = self._tail * (width2 + (error / norm) ** 2)
        return previous * (shifted / (shifted + width2 + delta**2))

    def _forecast(self, u, dt, trace, last, age, residual, state, root):
        t = min(max(dt / (self._period or dt), _TINY), _SQUARE_LIMIT * _ROOT)
        elapsed = t + age
        trace = trace + (-np.expm1(-t / self._poles))[:, None] * (u - trace)
        rho = np.exp(-t * self._latent_decay)
        state = rho * state
        root = np.hypot(rho * root, np.sqrt(-np.expm1(-2 * t * self._latent_decay)))
        center = self._bias + self._shift
        center[1] += (trace.ravel() - self._xbar) @ self._coef
        carry = residual * np.exp(-elapsed * self._decay)
        driven = np.where(self._rate, last + elapsed * center, center + carry)
        loc = np.vstack((last, driven + self._load * state[:, None]))
        scale = self._scale.copy()
        growth = np.sqrt(elapsed)
        scale[0] *= growth
        scale[1:] *= np.where(self._rate, growth, 1.0)
        np.maximum(scale, _MIN_STD, out=scale)
        std = scale.copy()
        std[1:] = np.hypot(scale[1:], self._load * root[:, None])
        loc[:, ~self._evidence] = last[~self._evidence]
        std[:, self._step == 0] = _EPS
        return loc, std, trace, center, state, root, scale

    def _initial(self):
        last = _relative(self._last, self._origin, self._unit)
        return (
            self._trace,
            np.where(np.isfinite(last), last, 0.0),
            self._age,
            self._residual,
            self._state,
            self._root,
        )

    def _predictive_weights(self):
        h = self._hazards[:, None, None]
        bank = (1 - h) * self._bank + h * self._prior
        return bank, (self._hazard_mass[:, None, :] * bank).sum(0)

    @staticmethod
    def _blend(loc, std, prior):
        mean = (loc * prior).sum(0)
        # A dispersion proxy, not the variance of an infinite-variance law.
        return mean, np.hypot.reduce(np.sqrt(prior) * np.hypot(std, loc - mean))

    def _raw_mean(self, mean):
        # An intermediate product can overflow even for a representable sum.
        with np.errstate(over="ignore"):
            raw = self._origin + self._unit * mean
            if np.isinf(raw).any():
                raw = 2 * (self._origin / 2 + self._unit * (mean / 2))
                raw = raw.clip(-np.finfo(float).max, np.finfo(float).max)
        return raw

    def predict_model(
        self, model: str, action_u: np.ndarray, dt: float
    ) -> tuple[np.ndarray, np.ndarray]:
        u, t = self._inputs(action_u, dt)
        loc, std, *_ = self._forecast(u, t, *self._initial())
        if model == "bma":
            mean, scale = self._blend(loc, std, self._predictive_weights()[1])
        else:
            j = ("P", "B", "A").index(model)
            mean, scale = loc[j], std[j]
        with np.errstate(over="ignore"):
            raw_scale = abs(self._unit) * scale
        return self._raw_mean(mean), raw_scale.clip(math.ulp(0.0), np.finfo(float).max)

    def predict_next(self, action_u: np.ndarray, dt: float) -> tuple[np.ndarray, np.ndarray]:
        return self.predict_model("bma", action_u, dt)

    def predict_horizon(self, actions, dts):
        """Open forecast at one origin. Each rival follows its own mean path.
        Mixture probabilities remain those known at that origin."""
        trace, last, age, residual, state, root = self._initial()
        _, prior = self._predictive_weights()
        means = []
        levels = np.broadcast_to(last, residual.shape)
        for j, (action, dt) in enumerate(zip(actions, dts, strict=True)):
            u, t = self._inputs(action, dt)
            loc, _, trace, center, state, root, _ = self._forecast(
                u, t, trace, last, age, residual, state, root
            )
            if j:
                loc[1:] += np.where(self._rate, levels - last, 0.0)
            means.append(self._raw_mean((prior * loc).sum(0)))
            age = np.zeros_like(age)
            levels = loc[1:]
            residual = levels - center
        return np.asarray(means).reshape(-1, self.n_channels)

    def _compete(self, bank, logp, mask):
        # Marginal likelihood of each switching rate, *before* assimilating y.
        like = np.exp(np.maximum(logp - logp.max(0), math.log(_TINY)))
        posterior = bank * like
        evidence = posterior.sum(1)
        update = posterior / np.maximum(evidence[:, None, :], _TINY)
        self._bank = np.where(mask, update, self._bank)
        hazard = _normalize(self._hazard_mass * evidence)
        self._hazard_mass = np.where(mask, hazard, self._hazard_mass)
        self._weights = (self._hazard_mass[:, None, :] * self._bank).sum(0)

    def _explain(self, y, loc, std, mask, prob):
        # Compare routine dynamics, a displaced anchor, and a sustained
        # displacement following the expected trajectory. A broad onset
        # density admits first surprises without requiring a particular size.
        model = np.where(self._supported, prob, 0.0)
        center = loc[1] + model * (loc[2] - loc[1])
        scale = std[1] + model * (std[2] - std[1])
        error = y - center

        def mixture(r):
            return np.logaddexp(
                _logp(r, self._nu[1]) + np.log(np.maximum(1.0 - model, _TINY)),
                _logp(r, self._nu[2]) + np.log(np.maximum(model, _TINY)),
            )

        routine = mixture(error / scale) - np.log(scale)
        displaced = _logp((y - loc[0]) / std[0], self._nu[0]) - np.log(std[0])
        width = np.hypot(scale, 1.0)
        broad = -_LOG_C[0] + np.log(width) - 2 * np.log(np.hypot(width, error))
        uncertainty = scale * np.sqrt(1 + 1 / np.maximum(self._run, 1.0))
        continuing = mixture((error - self._offset) / uncertainty) - np.log(uncertainty)
        # On renewal pay half a log observation per additional offset.
        # Complexity comes from lived support, never a magnitude test.
        h = np.sqrt(self._tail)
        base = h / (1 + 2 * h)
        onset = h * base
        prior = (1 - h) * self._explanations
        prior[0] += base
        prior[1] += onset
        start = np.log(onset) + broad
        stay = np.log(np.maximum(prior[2], _TINY)) + continuing
        forcing = np.logaddexp(start, stay)
        evidence = np.stack((routine + np.log(prior[0]), displaced + np.log(prior[1]), forcing))
        update = _normalize(np.exp(evidence - evidence.max(0)))
        self._explanations = np.where(mask, update, self._explanations)
        # Collapse the continuing histories to their conditional first moment.
        carried = self._run * np.exp(stay - forcing)
        self._offset = np.where(
            mask, (carried * self._offset + error) / (1 + carried), self._offset
        )
        self._run = np.where(mask, 1 + carried, self._run)
        return self._explanations[2]

    def _assimilate(self, y, mask, loc, z, scale, center, state, root, contamination):
        # Inverse-scale mixture, one step of reweighted square-root information
        # filtering. The two alternatives keep separate latent states, so B
        # does not see the action input even indirectly via the A posterior.
        precision = _precision(z[1:], self._nu[1:], contamination[1:])
        w = precision * self._precision_vote * mask / scale[1:] ** 2
        post = 1 / np.sqrt(1 / root**2 + (self._load**2 * w).sum(1))
        self._state = state + post**2 * (self._load * w * (y - loc[1:])).sum(1)
        self._root = post
        # Recenter the short-lived carry when the competing anchor moves.
        carry = loc[1:] - center
        gain = np.minimum(1.0, precision)
        updated = carry + gain * (y - loc[1:])
        error = y - center + self._shift
        shift = self._displacement(error, self._previous_error, self._scale[1:])
        shift = np.where(self._rate, 0.0, shift)
        width = np.hypot(1.0, self._scale[1:])
        stable = (width / np.hypot(width, self._shift - shift)) ** 2
        # Both coordinate systems must attenuate the new evidence. A small
        # change of anchor must never reintroduce the full raw innovation.
        updated = stable * updated + (1 - stable) * gain * (error - shift)
        self._shift = np.where(mask, shift, self._shift)
        self._previous_error = np.where(mask, error, self._previous_error)
        self._residual = np.where(mask, updated, self._residual)

    def observe(
        self, action_u: np.ndarray, dt: float, values: np.ndarray
    ) -> dict[str, float | int | bool]:
        u, t = self._inputs(action_u, dt)
        raw = np.asarray(values, dtype=float)
        if raw.shape != (self.n_channels,):
            raise ValueError("invalid observation shape")
        seen = np.isfinite(raw)
        if not self._period:
            self._period = t
        bank, prior = self._predictive_weights()
        loc, std, self._trace, center, state, root, scale = self._forecast(u, t, *self._initial())
        mean, spread = self._blend(loc, std, prior)
        y = _relative(np.where(seen, raw, self._last), self._origin, self._unit)
        with np.errstate(over="ignore", invalid="ignore"):
            z = (y - loc) / std
            width = self._grid / std
        # Mask before all state updates and shared reductions. Even a zero
        # weight cannot shield the other coordinates from an infinity.
        unsafe = ~((abs(z) + width <= _SQUARE_LIMIT).all(0) & np.isfinite(y))
        active = seen & self._valid & (self._step != 0)
        unavailable = (unsafe & active & self._evidence).any()
        usable = seen & (~unsafe | (self._step == 0))
        active &= ~unsafe
        fit = active & self._evidence
        if unsafe.any():
            y[unsafe] = loc[0, unsafe]
            z[:, unsafe] = width[:, unsafe] = 0.0
        broad = -_LOG_C[0] - np.log1p(z * z) + np.log(self._tail)
        total = np.logaddexp(broad, _logp(z, self._nu) + np.log(np.maximum(1 - self._tail, _TINY)))
        logp = total - np.log(std)
        coin = self._rng.random()
        pit, mass = _pit(z, self._nu, width, coin, tail=self._tail)
        logp = np.where(width > 0, np.log(np.maximum(mass, _TINY)), logp)
        rank = (prior * pit).sum(0)
        pairs = usable & self._valid
        direction = ((raw > self._last).astype(float) - (raw < self._last)) * np.sign(self._unit)
        if not unavailable:
            self._update_bias(rank, coin, direction, fit, loc, std, prior, width)
        self._repeats += pairs & (raw == self._last)
        self._pairs += pairs
        self._compete(bank, logp, fit)
        # Weight the decomposition by the pre-observation coupling, so the
        # same innovation cannot both assign and vindicate its own model.
        c = self._coupling * self._supported
        q = self._explain(y, loc, std, fit, c)
        self._assimilate(y, fit, loc, z, scale, center, state, root, np.exp(broad - total))
        self._first = np.where(usable & ~self._valid, raw, self._first)
        with np.errstate(over="ignore"):
            delta = np.where(usable, raw - self._first, 0.0)
        if np.isinf(delta).any():
            delta = np.where(np.isinf(delta), raw / 2 - self._first / 2, delta)
        fresh = (self._step == 0) & (delta != 0)
        self._unit[fresh] = delta[fresh]
        self._origin[fresh] = self._first[fresh]
        self._step = np.where(self._step == 0, delta, self._step)
        self._group_update(raw, usable)
        self._last = np.where(usable, raw, self._last)
        self._age = np.where(usable, 0.0, self._age + min(t / self._period, _SQUARE_LIMIT * _ROOT))
        self._valid |= usable
        row = self._ring[self._length % self.workspace_capacity]
        row[0] = t
        row[1 : 1 + self.n_actions] = u
        row[1 + self.n_actions :] = np.where(seen, raw, np.nan)
        self._length += 1
        self.ticks += 1
        exposure = self._allocation * fit
        own = exposure * c
        other = exposure * (1 - c)
        weight = self._allocation * active
        self._summary = dict(
            ticks=self.ticks,
            regime=self.regime,
            channels=self.n_channels,
            arrived=int(seen.sum()),
            coverage=float(seen.mean()),
            coupling=_average(c, exposure * self._supported),
            self_effect=_average(_quality((loc[2] - loc[1]) / std[1]), own),
            coupled_excess=_average(q, own),
            uncoupled_excess=_average(q, other),
            innovation=_average(_quality((y - mean) / spread), weight),
            uncertainty=_average(_quality(spread), weight),
            cal_bias=math.nan if unavailable else self._cal_bias,
            coupled_supported=bool(own.sum()),
            uncoupled_supported=bool(other.sum()),
        )
        if self._length % self.fit_cadence == 0:
            self._consolidate()
        return self.snapshot()

    def state_bytes(self) -> bytes:
        """Canonical binary arrays and scalar metadata. No executable objects."""
        arrays = []
        scalars = {}
        layout = []
        for name, value in sorted(vars(self).items()):
            if isinstance(value, np.ndarray):
                payload = value.tobytes(order="C")
                layout.append((name, value.dtype.str, value.shape, len(payload)))
                arrays.append(payload)
            elif name != "_rng":
                scalars[name] = value
        meta = json.dumps(
            [scalars, self._rng.bit_generator.state, layout], sort_keys=True, separators=(",", ":")
        ).encode()
        payload = b"".join((_MAGIC, struct.pack("<Q", len(meta)), meta, *arrays))
        return hashlib.sha256(payload).digest() + payload

    @classmethod
    def from_state_bytes(cls, data: bytes) -> "LifelongBodyCore":
        """Validate against the constructor's schema before accepting any state."""
        try:
            return cls._restore(data)
        except (KeyError, TypeError, OverflowError, struct.error, RecursionError) as exc:
            raise ValueError("invalid checkpoint") from exc

    @classmethod
    def _restore(cls, data):
        digest = hashlib.sha256()
        head, payload = data[: digest.digest_size], memoryview(data)[digest.digest_size :]
        digest.update(payload)
        if head != digest.digest() or bytes(payload[: len(_MAGIC)]) != _MAGIC:
            raise ValueError("corrupt or unsupported checkpoint")
        pos = len(_MAGIC)
        (length,) = struct.unpack_from("<Q", payload, pos)
        pos += struct.calcsize("<Q")
        meta = json.loads(bytes(payload[pos : pos + length]), object_pairs_hook=_unique_fields)
        if not isinstance(meta, list):
            raise ValueError("invalid checkpoint metadata")
        scalar, rng, layout = meta
        pos += length
        # Bound allocations by actual payload bytes, even for re-hashed input.
        d, a, w = (_positive(scalar[k]) for k in ("n_channels", "n_actions", "workspace_capacity"))
        if (w * (1 + a + d) + a * d) * np.dtype(float).itemsize > len(payload) - pos:
            raise ValueError("impossible checkpoint dimensions")
        instance = cls(
            n_channels=d,
            n_actions=a,
            workspace_capacity=w,
            fit_cadence=scalar["fit_cadence"],
            alpha=scalar["alpha"],
            seed=scalar["seed"],
        )
        fields, arrays = {}, {}
        for name, value in sorted(vars(instance).items()):
            if isinstance(value, np.ndarray):
                arrays[name] = value
            elif name != "_rng":
                fields[name] = value
        _check_types(scalar, fields)
        _check_types(rng, instance._rng.bit_generator.state)
        instance._rng.bit_generator.state = rng
        if rng != instance._rng.bit_generator.state:
            raise ValueError("invalid random state")
        # Match the exact generated layout, never deserialize a supplied dtype.
        expected = [(k, v.dtype.str, v.shape, v.nbytes) for k, v in arrays.items()]
        if (
            json.dumps(layout) != json.dumps(expected)
            or sum(v.nbytes for v in arrays.values()) != len(payload) - pos
        ):
            raise ValueError("invalid checkpoint layout")
        for name, array in arrays.items():
            array[...] = np.frombuffer(
                payload, dtype=array.dtype, count=array.size, offset=pos
            ).reshape(array.shape)
            pos += array.nbytes
            if name == "_ring":
                valid = ~np.isinf(array)
            elif name == "_nu":
                valid = np.isin(array, _DF)
            else:
                valid = np.isfinite(array)
            if not valid.all():
                raise ValueError(f"invalid checkpoint array {name}")
        vars(instance).update(scalar)
        instance._validate_restored()
        return instance

    def _validate_restored(self):
        s = self._summary
        for name, axis in (
            ("_allocation", 0),
            ("_hazard_mass", 0),
            ("_prior", 0),
            ("_bank", 1),
            ("_weights", 0),
            ("_explanations", 0),
        ):
            p = getattr(self, name)
            if (p < 0).any() or (p > 1 + _ROOT).any() or (abs(p.sum(axis) - 1) > _ROOT).any():
                raise ValueError(f"invalid probability array {name}")
        populated = self._ring[: self._length, : 1 + self.n_actions]
        if not np.isfinite(populated).all() or (populated[:, 0] <= 0).any():
            raise ValueError("invalid recorded time or exposure")
        if (self._group < 0).any() or (self._group >= self.n_channels).any():
            raise ValueError("invalid group index")
        if (self._tail <= 0).any() or (self._tail > 1).any():
            raise ValueError("invalid tail mass")
        for name in ("_poles", "_root", "_scale"):
            if (getattr(self, name) <= 0).any():
                raise ValueError(f"nonpositive array {name}")
        for name in ("_grid", "_age", "_decay", "_latent_decay", "_run", "_precision_vote"):
            if (getattr(self, name) < 0).any():
                raise ValueError(f"negative array {name}")
        for name in ("_hazards", "_coupling", "_redundancy"):
            x = getattr(self, name)
            if (x < 0).any() or (x > 1).any():
                raise ValueError(f"invalid fraction {name}")
        if (
            not 0 <= self._length <= self.ticks
            or self.regime < 0
            or not math.isfinite(self._period)
            or self._period < 0
            or bool(self._length) != bool(self._period)
            or (s["ticks"], s["regime"], s["channels"])
            != (self.ticks, self.regime, self.n_channels)
            or not 0 <= s["arrived"] <= self.n_channels
            or s["coverage"] != s["arrived"] / self.n_channels
            or not 0 <= self._cal_mass <= 1
            or (self._cal_mass == 0) != math.isnan(self._cal_bias)
            or abs(self._cal_bias) > 1
            or not (math.isnan(s["cal_bias"]) or s["cal_bias"] == self._cal_bias)
            or any(isinstance(v, float) and abs(v) > 1 for v in s.values())
            or np.any(self._repeats < 0)
            or np.any(self._repeats > self._pairs)
            or np.any(self._pairs > max(0, self._length - 1))
            or np.any(self._unit == 0)
        ):
            raise ValueError("inconsistent checkpoint state")
