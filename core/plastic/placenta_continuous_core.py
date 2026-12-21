"""Controlled decay modes, masked latent filtering and randomized reversal tests.

Times are ratios to the fit sample's median period. Scores are log densities
in learned level units (raw log densities change under a change of units).
Unexplained persistent variation is an estimate, not proof of its source.

Background: continuous-discrete identification (arXiv:2308.11933), betting
on bounded observations (arXiv:2010.09686). The reversal test assumes fresh
independent assignment and a persistent ordering of potential responses per
frozen projection. Its risk budget covers one bank, not repeated restarts.
"""

from collections.abc import Sequence
import hashlib
import json
import math
import operator
import os
from pathlib import Path
from statistics import NormalDist
import tempfile

import numpy as np


_EPS = np.finfo(float).eps


def _index(value):
    if isinstance(value, (bool, np.bool_)):
        raise ValueError("expected integer")
    return operator.index(value)


def _time(dt):
    dt = float(dt)
    if not math.isfinite(dt) or dt <= 0:
        raise ValueError("expected positive finite elapsed time")
    return dt


def _density(error, variance):
    return -0.5 * (np.log(2 * np.pi * variance) + error**2 / variance)


def _bet(coefficients, score):
    """Integrate all stakes exactly in the Bernstein basis, independently per row.

    At n the active polynomial acquires mass 1/(n(n+1)) before multiplying
    by (1 + stake * score). Every basis polynomial integrates to 1/(n+1).
    The remaining 1/(n+1) is capital reserved for later starts.
    """
    n = coefficients.shape[-1]
    old = coefficients + 1 / (n * (n + 1))
    c = np.zeros((*old.shape[:-1], n + 1))
    fraction = np.arange(n + 1) / n
    c[..., :-1] = old * (1 - fraction[:-1])
    c[..., 1:] += old * fraction[1:] * (1 + np.asarray(score)[..., None])
    return c, c.mean(-1) + 1 / (n + 1)


def _next_axes(visits, wealth, threshold, recent):
    """Predictable allocation, vectorized over lives for null simulations.

    Time-changing a directional null account by a predictable choice preserves
    its supermartingale inequality (unselected accounts stay constant). Any
    reversal requires crossing on a null side. Ville + union over r axes
    therefore still gives alpha, conditional on stable ordering and fresh signs.
    """
    r = visits.shape[-1]
    unc = wealth.max(-1) < threshold
    first = np.where(unc, visits, np.inf).argmin(-1)
    # Normalize opposing wealth by the 1/(n+1) reserve for unstarted bets.
    # Once per scan revisit the least sampled direction, even if unpromising.
    opposing = np.take_along_axis(recent, wealth.argmin(-1)[..., None], -1)[..., 0]
    focus = ((visits + 1) * wealth.min(-1) * (1 + opposing)).argmax(-1)
    explore = visits.sum(-1) % (r + 1) == 0
    return np.where(explore, visits.argmin(-1), np.where(unc.any(-1), first, focus))


def _views(y, dt, stop):
    """Differences use the preceding arrival of this coordinate only."""
    valid = np.isfinite(y)
    first = valid[:stop].argmax(0)
    origin = np.where(valid[:stop].any(0), y[first, np.arange(y.shape[1])], 0.0)
    delta = y - origin
    size = np.where(valid[:stop], np.abs(delta[:stop]), 0.0)
    peak = size.max(0)
    direction = np.sign(delta[size.argmax(0), np.arange(y.shape[1])])
    active = peak > 0
    # Signed orientation gives the same coordinates even after sign flips.
    unit = np.where(active, direction * peak, 1.0)
    levels = delta / unit
    count = valid[:stop].sum(0).clip(min=1)
    mean = np.nansum(levels[:stop], axis=0) / count
    spread = np.sqrt(np.nansum((levels[:stop] - mean) ** 2, axis=0) / count)
    unit *= np.where(active, spread, 1.0)
    levels = delta / unit
    last = np.maximum.accumulate(np.where(valid, np.arange(len(y))[:, None], -1), axis=0)
    prev = np.roll(last, 1, axis=0)
    prev[0] = -1
    t = dt.cumsum()
    gap = np.where(prev >= 0, t[:, None] - t[prev], 1.0)
    before = levels[prev, np.arange(y.shape[1])]
    rates = np.where(prev >= 0, (levels - before) / gap, np.nan)
    return origin, unit, active, levels, rates, gap


def _design(u, dt, tau):
    trace = np.zeros((len(tau), u.shape[1]))
    result = np.ones((len(u), 1 + trace.size))
    for i, (a, t) in enumerate(zip(u, dt, strict=True)):
        trace += -np.expm1(-t / tau[:, None]) * (a - trace)
        result[i, 1:] = trace.ravel()
    return result


def _groups(levels):
    seen = np.isfinite(levels)
    groups = {}
    for j, key in enumerate(np.packbits(seen.T, axis=1)):
        groups.setdefault(key.tobytes(), []).append(j)
    return [(np.flatnonzero(seen[:, cols[0]]), cols) for cols in groups.values()]


def _coding(a, count):
    """Zero excitation for an unknown input. Center only on supported IDs."""
    known = np.bincount(a, minlength=count) > 0
    return np.diag(known.astype(float)) - np.outer(known, known) / known.sum()


def _regress(design, data, stop, groups, dt, gap):
    """SVD ridge path with an unpenalized intercept. Each group has one mask.

    Grid in fractions of leading design power, from numerical precision to
    full shrinkage. A noise-to-signal floor suppresses inverse leverage in
    near-null directions. An exact relationship can still fit to precision.
    """
    n, d = data.shape
    grid = np.array([_EPS, 1 / stop, 1 / math.sqrt(stop), 1.0])
    weights = np.zeros((design.shape[1], d, len(grid)))
    residual = np.full((n, d, len(grid)), np.nan)
    if dt is not None:
        integral = np.cumsum(design * dt[:, None], axis=0)
    for rows, cols in groups:
        if dt is None:
            X = design[rows]
        else:
            X = np.diff(integral[rows], axis=0) / gap[rows[1:], cols[0], None]
            rows = rows[1:]
        count = rows.searchsorted(stop)
        if not count:
            continue
        indices = np.ix_(rows, cols)
        obs = data[indices]
        x0 = X[:count, 1:].mean(0)
        y0 = obs[:count].mean(0)
        beta = weights[:, cols]
        if len(x0) and count > X.shape[1]:
            u, s, vt = np.linalg.svd(X[:count, 1:] - x0, full_matrices=False)
            y = obs[:count] - y0
            valid = s > s[0] * max(X.shape[1], count) * _EPS
            projected = u[:, valid].T @ y
            energy = (y * y).sum(0)
            noise = ((y - u[:, valid] @ projected) ** 2).sum(0)
            floor = noise / np.maximum(energy, np.finfo(float).tiny)
            penalty = np.maximum(floor[:, None], grid * s[0] ** 2)
            power = s[valid, None, None]
            shrunk = (power * projected[:, :, None]) / (power**2 + penalty)
            beta[1:] = np.einsum("fp,fdg->pdg", vt[valid], shrunk)
        beta[0] = y0[:, None] - np.einsum("p,pdg->dg", x0, beta[1:])
        weights[:, cols] = beta
        residual[indices] = obs[:, :, None] - (X @ beta.reshape(len(beta), -1)).reshape(
            len(X), len(cols), -1
        )
    return weights, residual


def _models(tau, actions):
    yield [0]
    for j in range(len(tau)):
        cols = list(range(1 + j * actions, 1 + (j + 1) * actions))
        yield [0, *cols]
        # Opposite-signed neighboring modes permit a delayed peak.
        if j:
            yield [0, *(i - actions for i in cols), *cols]


def _correlation(fit):
    xy = fit[1:] * fit[:-1]
    power = np.where(np.isfinite(xy), fit[1:] ** 2 + fit[:-1] ** 2, 0.0).sum(0)
    return np.clip(2 * np.nansum(xy, axis=0) / np.maximum(power, _EPS), 0, 1 - _EPS)


def _horizons(n):
    """Score only complete forecasts. Consecutive h-step errors share h-1
    increments, so weight by 1/h and give each endpoint one total vote.
    """
    horizons = 1 << np.arange(n.bit_length())
    weights = np.zeros(n)
    weights[horizons - 1] = 1 / horizons
    total = weights.cumsum()
    for h in horizons:
        yield h, weights[h - 1] / total[h - 1 :]


def _integrated_loss(err, gap, var, rho):
    """Forecast the same arrivals from dyadic distances back in the tail.

    Split rate error into independent and persistent parts using the fit
    prefix lag correlation. The latter's variance grows as elapsed time squared.
    Score the integrated forecasts in level units, once per endpoint.
    """
    observed = np.isfinite(err)
    zero = np.zeros((1, err.shape[1]))
    increments = np.vstack((zero, np.cumsum(np.where(observed, err * gap, 0.0), axis=0)))
    power = np.vstack((zero, np.cumsum(np.where(observed, gap**2, 0.0), axis=0)))
    elapsed = np.vstack((zero, np.cumsum(np.where(observed, gap, 0.0), axis=0)))
    cost = np.zeros_like(err)
    for h, weight in _horizons(len(err)):
        change = increments[h:] - increments[:-h]
        spread = (1 - rho) * (power[h:] - power[:-h]) + rho * (elapsed[h:] - elapsed[:-h]) ** 2
        variance = np.maximum(spread, gap[h - 1 :] ** 2) * var
        cost[h - 1 :] -= weight[:, None] * _density(change, variance)
    return cost


def _level_loss(residual, left, times, last):
    """Compare finite reversion to a unit root at the same forecast origins.

    Use the last actual arrival as anchor, including across gaps. A walk
    spends q per elapsed time, estimated strictly before the forecast fold.
    """
    fit = residual[:left]
    rho = _correlation(fit)
    var = np.nansum(fit**2, axis=0) / np.isfinite(fit).sum(0).clip(min=1)
    cols = np.arange(fit.shape[1])
    prev = last[: left - 1]
    delta = fit[1:] - fit[prev, cols]
    elapsed = times[1:left, None] - times[prev.clip(min=0)]
    usable = np.isfinite(delta) & (prev[..., None] >= 0)
    power = np.divide(delta**2, elapsed[..., None], out=np.zeros_like(delta), where=usable)
    q = np.maximum(power.sum(0) / usable.sum(0).clip(min=1), _EPS)
    tail = residual[left:]
    score = np.zeros_like(tail)
    walk = np.zeros_like(tail)
    for h, weight in _horizons(len(tail)):
        start = last[left - 1 : len(residual) - h].clip(min=0)
        age = (times[left + h - 1 :, None] - times[start])[..., None]
        anchor = residual[start, cols]
        decay = rho**age
        future = tail[h - 1 :]
        w = weight[:, None, None]
        score[h - 1 :] -= w * _density(
            future - decay * anchor, np.maximum(var * (1 - decay**2), _EPS)
        )
        walk[h - 1 :] -= w * _density(future - anchor, np.maximum(q * age, _EPS))
    return score, walk


def _select_responses(a, views, dt, tau, actions, stop):
    """Expanding origins *inside* the fit prefix, scoring common raw arrivals.

    The outer chronological tail remains untouched for factor validation.
    Grid indices carry across folds, never observations or fitted coefficients.
    """
    _, _, active, levels, rates, gap = views
    candidates = list(_models(tau, actions))
    last = np.maximum.accumulate(
        np.where(np.isfinite(levels[:stop]), np.arange(stop)[:, None], -1), axis=0
    )
    times = dt.cumsum()
    # Same fifths as the outer split, with two fifths of fit history at birth.
    edges = np.unique(np.maximum(1, np.arange(2, 6) * stop // 5))
    scores = {}
    for left, right in zip(edges[:-1], edges[1:], strict=True):
        coding = _coding(a[:left], actions)
        design = _design(coding[a[:right]], dt[:right], tau)
        groups = _groups(levels[:right])
        held = slice(left, right)
        # All rivals abstain on unsupported interventions. Otherwise an
        # unseen action is scored as evidence against every driven model.
        supported = np.bincount(a[:left], minlength=actions)[a[held]] > 0
        common = np.isfinite(rates[held]) & supported[:, None]
        for diff, target in enumerate((levels, rates)):
            for j, cols in enumerate(candidates):
                _, res = _regress(
                    design[:, cols], target[:right], left, groups, dt[:right] if diff else None, gap
                )
                count = np.isfinite(res[:left, :, 0]).sum(0)
                var = np.maximum(
                    np.nansum(res[:left] ** 2, axis=0) / count.clip(min=1)[:, None], _EPS
                )
                tail = res[held]
                if diff:
                    integrated = _integrated_loss(
                        tail.reshape(len(tail), -1),
                        np.repeat(gap[held], tail.shape[-1], axis=1),
                        var.ravel(),
                        _correlation(res[:left]).ravel(),
                    ).reshape(tail.shape)
                    options = [(False, integrated, 1)]
                else:
                    level, walk = _level_loss(res, left, times[:right], last)
                    # Finite levels estimate a centre and reversion. A walk
                    # has neither, since the intercept cancels on differencing.
                    options = [(False, level, 2), (True, walk, 0)]
                mask = common & (np.isfinite(levels[:left]).sum(0) > 1)
                # Refit the nuisance law at every origin. Pay its full code
                # length once per fold, even on a short validation stretch.
                # The action design keeps its per-prediction complexity cost.
                penalty = np.where(mask.any(0), np.log1p(count) / 2, 0.0)
                design_cost = (len(cols) - 1) * mask.sum(0) / count.clip(min=1)
                for diffuse, cost, nuisance in options:
                    total = np.where(mask[:, :, None], cost, 0.0).sum(0)
                    total += ((design_cost + nuisance) * penalty)[:, None]
                    key = (2 * j + diff, diffuse)
                    scores[key] = scores.get(key, 0.0) + total
    if not scores:
        return np.zeros(len(active), int), np.zeros(len(active), int), np.zeros_like(active)
    costs = np.stack(list(scores.values()))
    order = costs.min(2).argmin(0)
    order[~active] = 0
    grid = costs[order, np.arange(len(order))].argmin(1)
    choices, diffuse = np.asarray(list(scores))[order].T
    return choices, grid, diffuse.astype(bool)


def _cadences(levels, stop):
    """Group synchronous sample-and-hold rows from fit observations alone."""
    clocks = {}
    for j in np.flatnonzero(np.isfinite(levels[:stop]).all(0)):
        changes = 1 + np.flatnonzero(np.diff(levels[:stop, j]))
        stride = np.gcd.reduce(np.diff(changes))
        if stride > 1:
            clocks.setdefault((stride, changes[0] % stride), []).append(j)
    return clocks


def _refresh_models(design, levels, stop, clocks, candidates):
    """Estimate level contrasts between successive refreshes. Differences
    cancel a persistent external offset, including within an early fit fold.
    Select on later changes against zero and attach the median level back.
    """
    for (stride, phase), js in clocks.items():
        rows = np.arange(phase, stop, stride)
        js = np.array(js)
        y = levels[np.ix_(rows, js)]
        dy = np.diff(y, axis=0)
        count = len(dy)
        if not count:
            continue
        X = design[rows]
        dx = np.diff(X, axis=0)
        dx[:, 0] = 1
        groups = [(np.arange(count), np.arange(len(js)))]
        edges = np.unique(np.arange(2, 6) * count // 5)
        # A level's intercept cancels under differencing. Compare to both
        # no change and the lived drift, without credit for a fitted drift.
        best = np.minimum(
            np.sum(abs(dy[edges[0] :]), axis=0),
            sum(
                np.sum(abs(dy[cut:end] - np.median(dy[:cut], axis=0)), axis=0)
                for cut, end in zip(edges[:-1], edges[1:], strict=True)
                if cut
            ),
        )
        selected = np.zeros(len(js), int)
        for j, cols in enumerate(candidates[1:], 1):
            if edges[0] <= len(cols):
                continue
            score = 0
            for cut, end in zip(edges[:-1], edges[1:], strict=True):
                coeff, errors = _regress(dx[:, cols], dy, cut, groups, None, None)
                score = score + np.sum(abs(errors[cut:end] + coeff[0]), axis=0)
            # Charge the fitted model once, at the resolution of the full
            # refresh record. Early folds already pay extra predictive error.
            score *= math.exp((len(cols) - 1) * math.log(count) / (2 * count))
            value = score.min(1)
            take = np.flatnonzero(value < best)
            best[take] = value[take]
            selected[take] = j
        for j in np.unique(selected[selected > 0]):
            yield stride, phase, js[selected == j], candidates[j][1:]


def _fresh_groups(levels, stop, refresh):
    for stride, phase, dest, cols in refresh:
        rows = np.arange(phase, stop, stride)
        for finite, group in _groups(levels[np.ix_(rows, dest)]):
            yield rows[finite], dest[group], cols


def _refresh_fit(design, levels, stop, refresh, beta, rate):
    """Fit refreshed changes with Cauchy weights to limit outside jumps."""
    for rows, dest, cols in _fresh_groups(levels, stop, refresh):
        X, y = design[np.ix_(rows, cols)], levels[np.ix_(rows, dest)]
        dx, dy = np.diff(X, axis=0), np.diff(y, axis=0)
        b = np.linalg.lstsq(dx, dy, rcond=None)[0]
        # Changes constrain timing. Absolute levels also constrain gain
        # when the only transition to an action coincided with a jump.
        both = np.vstack((dx, X))
        for _ in range(len(dx).bit_length()):
            level = y - np.median(y - X @ b, axis=0)
            errors = np.vstack((dy, level)) - both @ b
            power = np.maximum(_robust_power(errors), _EPS)
            weight = 1 / (1 + errors**2 / power)
            normal = np.einsum("nd,ni,nj->dij", weight, both, both)
            # Penalize coefficients in units of the fit signal to noise.
            ridge = power / np.maximum(np.mean(dy**2, axis=0), _EPS)
            normal += np.maximum(ridge, _EPS * len(dx))[:, None, None] * np.eye(len(cols))
            rhs = (weight * np.vstack((dy, level))).T @ both
            b = np.linalg.solve(normal, rhs[..., None])[..., 0].T
        beta[:, dest] = 0
        beta[np.ix_(cols, dest)] = b
        beta[0, dest] = np.median(y - X @ b, axis=0)
        rate[dest] = False


def _responses(design, views, dt, tau, actions, split, selection):
    """Refit selected view, decay modes and ridge for each coordinate."""
    _, _, active, levels, rates, gap = views
    choices, grid, diffuse, refresh = selection
    beta = np.zeros((design.shape[1], len(active)))
    groups = _groups(levels)
    residual = np.full_like(levels, np.nan)
    candidates = list(_models(tau, actions))
    for idx in np.unique(choices):
        cols = candidates[idx // 2]
        dest = np.flatnonzero(choices == idx)
        target = rates if idx % 2 else levels
        coeff, err = _regress(design[:, cols], target, split, groups, dt if idx % 2 else None, gap)
        beta[np.ix_(cols, dest)] = coeff[:, dest, grid[dest]]
        residual[:, dest] = err[:, dest, grid[dest]]
    rate = choices % 2 == 1
    _refresh_fit(design, levels, split, refresh, beta, rate)
    residual[:, ~rate] = levels[:, ~rate] - design @ beta[:, ~rate]
    for stride, phase, dest, _ in refresh:
        rows = np.arange(phase, len(levels))
        source = rows - (rows - phase) % stride
        ix = np.ix_(rows, dest)
        held = np.ix_(source, dest)
        residual[ix] = np.where(levels[ix] == levels[held], residual[held], residual[ix])
    # A driftless walk is an integrator without a fitted rate intercept.
    # With a driven response the action sets a level and only its residual
    # diffuses. In both views fit q from innovations per sqrt(elapsed time).
    free = diffuse & (choices == 0)
    rate[free] = True
    beta[:, free] = 0.0
    for rows, cols in groups:
        picked = np.asarray(cols)[diffuse[cols]]
        if len(picked) and len(rows):
            ix = np.ix_(rows, picked)
            delta = np.diff(residual[ix], axis=0)
            residual[rows[0], picked] = np.nan
            ix = np.ix_(rows[1:], picked)
            residual[ix] = delta / np.sqrt(gap[ix])
    residual[:, ~active] = np.nan
    count = np.isfinite(residual[:split]).sum(0)
    var = np.maximum(np.nansum(residual[:split] ** 2, axis=0) / count.clip(min=1), _EPS)
    return beta, var, residual, rate


def _factor_path(residual, variance, dt, diffuse):
    """Candidate ranks from positive, shared lagged variation, including order zero."""
    d = len(variance)
    yield np.empty((d, 0)), np.empty(0), variance
    x = np.nan_to_num(residual / np.sqrt(variance), nan=0.0)
    # Independent diffusion already explains these innovations. Do not
    # reintroduce a stationary restoring force through the shared loading.
    x[:, diffuse] = 0.0
    lag = x[1:].T @ x[:-1]
    vals, vecs = np.linalg.eigh((lag + lag.T) / (2 * len(x)))
    modes = []
    times = []
    for value, v in zip(vals[::-1], vecs.T[::-1], strict=True):
        if value <= _EPS:
            break
        projection = x @ v
        rho = min(1 - _EPS, value / np.mean(projection**2))
        times.append(-np.median(dt) / math.log(rho))
        modes.append(v * math.sqrt(value))
        H = np.stack(modes, axis=1)
        H[diffuse] = 0.0
        # Leave a strictly positive independent innovation variance per row.
        power = (H * H).sum(1)
        H *= np.sqrt(variance / np.maximum(1.0, power + 1 / len(x)))[:, None]
        noise = np.maximum(variance - (H * H).sum(1), variance * _EPS)
        yield H, np.array(times), noise


def _prior(state, dt, tau):
    m, L = state
    rho = np.exp(-dt / tau)
    Q = -np.expm1(-2 * dt / tau)
    # QR of the stacked roots propagates P without subtracting covariances.
    root = np.hstack((rho[:, None] * L, np.diag(np.sqrt(Q))))
    return rho * m, np.linalg.qr(root.T, mode="r").T


def _assimilate(prior, residual, H, noise):
    m, L = prior
    seen = np.isfinite(residual)
    if not len(m) or not seen.any():
        return prior, 0.0
    h = H[seen]
    # Square-root information update in prior-whitened coordinates.
    whiten = 1 / np.sqrt(noise[seen])
    W = (h @ L) * whiten[:, None]
    upper = np.linalg.qr(np.vstack((np.eye(len(m)), W)), mode="r")
    root = np.linalg.solve(upper.T, L.T).T
    null = residual[seen] * whiten
    error = null - (h @ m) * whiten
    shift = np.linalg.solve(upper.T, W.T @ error)
    # Joint log likelihood ratio against clamping the latent coordinates
    # to zero. The determinant lemma avoids counting shared evidence twice.
    odds = (null @ null - error @ error + shift @ shift) / 2 - np.log(
        np.abs(upper.diagonal())
    ).sum()
    return (m + root @ shift, root), float(odds)


def _zero(k):
    return np.zeros(k), np.eye(k)


def _select_factor(residual, variance, dt, gap, rate, diffuse, split):
    best = np.inf
    winner = 0
    active = int(np.isfinite(residual[:split]).any(0).sum())
    for H, tau, noise in _factor_path(residual[:split], variance, dt[:split], diffuse):
        k = len(tau)
        state = _zero(k)
        loss = 0.0
        arrivals = 0
        for i, (err, t) in enumerate(zip(residual, dt, strict=True)):
            prior = _prior(state, t, tau) if k else state
            state, odds = _assimilate(prior, err, H, noise)
            if i >= split:
                # Score the joint predictive density, including simultaneous
                # dependence. 'odds' uses the prior, never the updated state.
                ll = _density(err, noise) - np.where(diffuse, 0.5, rate) * np.log(gap[i])
                loss -= float(np.nansum(ll)) + odds
                arrivals += np.isfinite(ll).sum()
        # Per-validation-block MDL cost for one loading per live coordinate
        # and one pole per mode. Forward selection stops at first non-gain.
        penalty = k * (active + 1) * math.log(split) * (len(dt) - split) / (2 * split)
        score = (loss + penalty) / max(1, arrivals)
        if score >= best:
            break
        winner, best, val = k, score, -loss / max(1, arrivals)
    return winner, float(val), float(best)


def _robust_power(x):
    """Zero-centred, Gaussian-consistent median square. Missing rows carry no vote."""
    n = np.isfinite(x).sum(0)
    values = np.sort(np.where(np.isfinite(x), np.abs(x), np.inf), axis=0)
    j = np.arange(len(n))
    median = (values[(n - 1) // 2, j] + values[n // 2, j]) / 2
    return (np.where(n, median, 0.0) / NormalDist().inv_cdf(0.75)) ** 2


def _supports_diffusion(residual, times):
    """Does residual variance grow with elapsed time or plateau?

    Compare Gaussian increments with variance V versus q*dt on the fit
    prefix alone. Give each dyadic lag equal weight. At the two fitted
    scales the quadratic terms cancel, leaving only the log variances.
    """
    live = np.isfinite(residual)
    x, t = residual[live], times[live]
    power, diffusion, log_time = [], [], []
    for lag in 1 << np.arange((len(x) // 2).bit_length()):
        dt = t[lag:] - t[:-lag]
        squared = (x[lag:] - x[:-lag]) ** 2
        power.append(squared.mean())
        diffusion.append((squared / dt).mean())
        log_time.append(np.log(dt).mean())
    return bool(power and np.mean(power) > np.mean(diffusion) * np.exp(np.mean(log_time)))


def _local_filter(residual, dt, split, rate, H, tau, noise, poles, driven, refresh):
    """Fit a scalar OU filter per level, conditional on the shared component.

    Split residual power using positive lag covariance on fit data. Give
    external offsets the scale of lived excursions, including those driven
    by actions. Score the diffusion Q(dt)=V*(1-exp(-2*dt/tau)) prospectively
    on the tail. The resulting law is fixed throughout online observation.
    """
    state = _zero(len(tau))
    errors = np.empty_like(residual)
    for i, (err, t) in enumerate(zip(residual, dt, strict=True)):
        prior = _prior(state, t, tau) if len(tau) else state
        state, _ = _assimilate(prior, err, H, noise)
        errors[i] = err - H @ state[0]
    fit = errors[:split].copy()
    fraction = _correlation(fit)
    measurement = noise * (1 - fraction)
    # Positive lag covariance identifies stationary local power. Only
    # where it is unidentified use the lived response as an offset prior.
    prior_power = np.where(fraction > 0, 0.0, driven)
    stationary = np.where(rate, 0.0, prior_power + noise * fraction)
    for stride, phase, dest, _ in refresh:
        stale = np.arange(len(errors)) % stride != phase
        errors[np.ix_(stale, dest)] = np.nan
    loss = np.zeros((len(poles), len(rate)))
    mean = np.zeros_like(loss)
    var = stationary
    for i, (err, t) in enumerate(zip(errors, dt, strict=True)):
        decay = t / poles[:, None]
        mean *= np.exp(-decay)
        var = np.exp(-2 * decay) * var - np.expm1(-2 * decay) * stationary
        seen = np.isfinite(err)
        total = var + measurement
        delta = np.where(seen, err - mean, 0.0)
        if i >= split:
            loss -= np.where(seen, _density(delta, total), 0.0)
        mean += var / total * delta
        var = np.where(seen, var * (measurement / total), var)
    # A positive empirical correlation that disappears on the fit record
    # cannot justify a longer local pole. Use real elapsed times up to the
    # first nonpositive lag, leaving unidentified coordinates unbounded.
    live = fraction > 0
    times = np.r_[0, dt[:split].cumsum()]
    for lag in 1 << np.arange((split - 1).bit_length()):
        if not live.any():
            break
        products = fit[lag:] * fit[:-lag]
        expired = live & np.isfinite(products).any(0) & (np.nansum(products, axis=0) <= 0)
        if expired.any():
            span = np.median(times[lag:] - times[:-lag])
            loss[np.ix_(poles > span, expired)] = np.inf
            live[expired] = False
    return poles[loss.argmin(0)], fraction, prior_power


def _band_loss(delta, sigma):
    """Gaussian expectation of max(Y,0)^2 for Y with mean delta."""
    z = delta / sigma
    cdf = (
        np.fromiter((math.erfc(-v / math.sqrt(2)) for v in z.flat), float, z.size).reshape(z.shape)
        / 2
    )
    return np.maximum(
        0.0,
        (sigma**2 + delta**2) * cdf + delta * sigma * np.exp(-z * z / 2) / math.sqrt(2 * math.pi),
    )


class PlacentaContinuousMind:
    def __init__(self, n_actions: int, n_channels: int, *, alpha: float = 0.01, seed: int = 0):
        self.n_actions = _index(n_actions)
        self.n_channels = _index(n_channels)
        if min(self.n_actions, self.n_channels) < 1 or not 0 < alpha < 1:
            raise ValueError("invalid dimensions or risk budget")
        self.alpha = float(alpha)
        self.seed = _index(seed)
        self._record = []
        self._regime = -1
        self.begin_new_regime()

    @property
    def regime_id(self):
        return self._regime

    @property
    def state_dim(self):
        return len(self._tau)

    def begin_new_regime(self):
        self._regime += 1
        self._start = len(self._record)
        self._fitted = False
        self._tau = np.empty(0)
        self._last = np.full(self.n_channels, np.nan)
        self._age = np.zeros(self.n_channels)
        self._accounts = []
        self._seen = 0
        self._pending = None
        self._windows = []
        return self._regime

    def record_length(self):
        return len(self._record)

    def record_ticks(self):
        return tuple((a, t, y.copy(), g) for a, t, y, g in self._record)

    def record_digest_upto(self, n):
        if not 0 <= _index(n) <= len(self._record):
            raise ValueError("invalid prefix")
        digest = hashlib.sha256()
        for a, t, y, g in self._record[:n]:
            digest.update(np.array([a, g], dtype="<i8").tobytes())
            digest.update(np.float64(t).tobytes())
            digest.update(y.tobytes())
        return digest.hexdigest()

    def _action(self, a):
        if not 0 <= _index(a) < self.n_actions:
            raise ValueError("invalid action")
        return int(a)

    def _values(self, y):
        y = np.array(y, dtype=float, copy=True)
        if y.shape != (self.n_channels,) or np.isinf(y).any():
            raise ValueError("expected a vector of finite values or NaNs")
        return y

    def _data(self):
        a, t, y, _ = zip(*self._record[self._start :], strict=True)
        return np.array(a), np.array(t), np.stack(y)

    def exploration_summary(self):
        if len(self._record) == self._start:
            return "[]"
        a, t, y = self._data()
        # Numeric only: counts, duration, coverage and successive changes.
        change = (y[1:] != y[:-1]) & np.isfinite(y[1:]) & np.isfinite(y[:-1])
        return json.dumps(
            [
                [
                    int(u),
                    int((a == u).sum()),
                    float(t[a == u].sum()),
                    float(np.isfinite(y[a == u]).mean()),
                    int(change[a[1:] == u].sum()),
                ]
                for u in np.unique(a)
            ],
            allow_nan=False,
        )

    def consolidate(self):
        if self._seen or self._pending is not None:
            raise ValueError("cannot replace a running challenge bank")
        if len(self._record) - self._start < 2:
            raise ValueError("need a fit prefix and validation tail")
        a, elapsed, y = self._data()
        cut = len(a) * 4 // 5
        self._period = float(np.median(elapsed[:cut]))
        dt = elapsed / self._period
        # Sample from the observed time range on a logarithmic grid. Include
        # the instantaneous limit to numerical precision at the shortest gap.
        shortest = dt[:cut].min()
        span = dt[:cut].sum()
        poles = np.r_[
            shortest / -np.log(_EPS),
            shortest * 2.0 ** np.arange(1 + np.floor(np.log2(span / shortest))),
        ]
        training = _views(y, dt, cut)
        clocks = _cadences(training[3], cut)
        design = _design(_coding(a[:cut], self.n_actions)[a], dt, poles)
        refresh = list(
            _refresh_models(design, training[3], cut, clocks, list(_models(poles, self.n_actions)))
        )
        order, grid, diffuse = _select_responses(a, training, dt, poles, self.n_actions, cut)
        # The refresh model won a separate contest on actual arrivals.
        for _, _, dest, _ in refresh:
            diffuse[dest] = False
        # A common reverting displacement can look like independent walks
        # on top of driven levels. Compare their joint predictive densities
        # on the outer tail before committing to independent diffusion.
        # A tail excursion cannot establish a unit root on its own. Check
        # driven residuals before differencing them. Keep free walks intact.
        base = order, grid, diffuse & (order == 0), refresh
        args = design, training, dt, poles, self.n_actions, cut
        bounded = _responses(*args, base)
        candidates = [(base, bounded)]
        times = dt[:cut].cumsum()
        for j in np.flatnonzero(diffuse & (order != 0)):
            diffuse[j] = _supports_diffusion(bounded[2][:cut, j], times)
        if np.any(diffuse & (order != 0)):
            option = order, grid, diffuse, refresh
            candidates.append((option, _responses(*args, option)))
        best = np.inf
        for option, fit in candidates:
            rank, density, loss = _select_factor(
                fit[2], fit[1], dt, training[-1], fit[3], option[2], cut
            )
            if loss < best:
                best, k, score, selection = loss, rank, density, option
                weights, var, res, self._rate = fit
        diffuse = selection[2]
        for H, tau, noise in _factor_path(res[:cut], var, dt[:cut], diffuse):
            if len(tau) == k:
                break
        driven = (design[:cut] @ weights).var(0)
        local, fraction, prior_power = _local_filter(
            res, dt, cut, self._rate, H, tau, noise, poles, driven, refresh
        )
        # The infinite pole was scored in the chronological response folds.
        # It has a diffusion coefficient, not a stationary variance.
        local[diffuse] = np.inf
        self._local_decay = 1.0 / local
        self._local = np.zeros(self.n_channels)

        full = _views(y, dt, len(a))
        self._origin, self._unit, self._active = full[:3]
        # Retain the original fit residuals and prospective errors in the
        # refit's coordinates. A short contiguous tail can be one excursion.
        ratio = training[1] / self._unit
        self._calibration = res * ratio
        self._input = _coding(a, self.n_actions)
        design = _design(self._input[a], dt, poles)
        beta, var, res, self._rate = _responses(
            design, full, dt, poles, self.n_actions, len(a), selection
        )
        response = np.where(self._rate, full[4], full[3])
        n = np.isfinite(response).sum(0).clip(min=1)
        center = np.nansum(response, axis=0) / n
        self._offset_var = np.maximum(np.nansum((response - center) ** 2, axis=0) / n, _EPS)
        self._bias = beta[0]
        G = beta[1:].reshape(len(poles), self.n_actions, -1)
        used = G.any(axis=(1, 2))
        self._poles = poles[used]
        self._G = G[used]
        power = (self._G**2).sum(1)
        total = power.sum(0)
        self._shares = np.divide(power, total, out=np.zeros_like(power), where=total > 0)
        # Without a learned intervention, only the empirically persistent
        # fraction of the preceding residual can set a nuisance baseline.
        self._carry_share = np.where((total == 0) & ~self._rate, _correlation(res), 0.0)
        for H, tau, noise in _factor_path(res, var, dt, diffuse):
            if len(tau) == k:
                break
        self._H, self._tau, self._noise = H, tau, noise
        self._measurement = np.where(self._rate, noise, noise * (1 - fraction))
        self._local_power = np.where(self._rate, 0.0, prior_power * ratio**2 + noise * fraction)
        self._measurement[diffuse & ~self._rate] = 0.0
        self._local_power[diffuse & ~self._rate] = noise[diffuse & ~self._rate]
        self._local_var = self._local_power.copy()
        self._state = _zero(len(tau))
        self._trace = np.zeros(self._G.shape[:2])
        self._stride = np.ones(self.n_channels, int)
        self._phase = np.zeros(self.n_channels, int)
        for stride, phase, dest, _ in refresh:
            self._stride[dest] = stride
            self._phase[dest] = phase
        self._last = self._origin.copy()
        self._age = np.zeros(self.n_channels)
        self._arrived = np.zeros(self.n_channels, dtype=bool)
        self._pending_effect = np.zeros(self.n_channels)
        self._windows = []
        self._fitted = True
        self._bank(y, a)
        for action, row, gap in zip(a, y, dt, strict=True):
            self._tick(action, row, gap)
        return dict(
            state_dim=self.state_dim,
            active_channels=int(self._active.sum()),
            validation_channels=int(training[2].sum()),
            n_challenge_axes=len(self._accounts),
            rate_channels=np.flatnonzero(self._rate).tolist(),
            local_timescales=[None if np.isinf(p) else float(p * self._period) for p in local],
            val_log_density=score,
            timescales=(self._poles * self._period).tolist(),
            challenge_pulse_ticks=self._pulse,
        )

    def _advance(self, trace, state, a, t, use_actions=True):
        step = -np.expm1(-t / self._poles[:, None])
        trace = trace + step * ((self._input[a] if use_actions else 0.0) - trace)
        prior = _prior(state, t, self._tau) if self.state_dim else state
        return trace, prior

    def _carry(self, elapsed):
        return self._local * np.exp(-self._local_decay * elapsed)

    def _local_prior(self, elapsed):
        exponent = -2 * self._local_decay * elapsed
        growth = np.where(self._local_decay == 0, elapsed, -np.expm1(exponent))
        return np.where(
            self._rate, 0.0, np.exp(exponent) * self._local_var + growth * self._local_power
        )

    def _forecast(self, trace, state, last, age, t, pending, include, elapsed):
        effect = np.einsum("la,lad->d", trace, self._G)
        drift = self._H @ state[0] + self._carry(elapsed) if include else np.zeros(self.n_channels)
        variance = (
            self._measurement + self._local_prior(elapsed) + ((self._H @ state[1]) ** 2).sum(1)
            if include
            else self._noise
        )
        step = np.where(self._local_decay == 0, np.sqrt(age), age)
        scale = self._unit * np.where(self._rate, step, 1.0)
        base = np.where(self._rate, last, self._origin)
        own = np.where(self._rate, pending + self._unit * t * effect, self._unit * effect)
        return (
            base + scale * (self._bias + drift) + own,
            scale**2 * variance,
            own,
            scale,
        )

    def _tick(self, a, y, t):
        adjacent = self._age == 0
        self._age += t
        self._trace, prior = self._advance(self._trace, self._state, a, t)
        mean, var, own, scale = self._forecast(
            self._trace, prior, self._last, self._age, t, self._pending_effect, True, t
        )
        innovation = y - mean
        observed = np.isfinite(y)
        mask = observed & self._active & (~self._rate | self._arrived)
        # Attribute the entire non-self excess, including its predictable part.
        carry = self._carry(t)
        raw = innovation / scale + self._H @ prior[0] + carry
        raw[~mask] = np.nan
        # If the measured cadence predicts a held reading, its old value
        # carries no new innovation. Any real change overrides that clock.
        held = (
            mask
            & adjacent
            & ((len(self._windows) - self._phase) % self._stride != 0)
            & (y == self._last)
            & self._arrived
        )
        raw[held] = np.nan
        ll = _density(innovation / self._unit, var / self._unit**2)
        ll[~mask] = np.nan
        local_var = self._local_prior(t)
        total = self._measurement + local_var
        self._state, odds = _assimilate(prior, raw - carry, self._H, total)
        # Under a unit root the previous displacement is part of the null.
        # Only a fresh increment can be evidence of an additional force.
        moving = (self._local_decay == 0) & ~self._rate
        excess = raw - carry
        odds += float(
            np.nansum(np.where(moving, 0.0, _density(excess, total) - _density(raw, self._noise)))
        )
        common = self._H @ self._state[0]
        # Conditional scalar update followed by marginalization over the
        # shared posterior. Missing levels retain the propagated prior.
        level = mask & ~self._rate & ~held
        gain = np.where(level, local_var / total, 0.0)
        common_var = ((self._H @ self._state[1]) ** 2).sum(1)
        self._local = carry + gain * np.where(level, raw - common - carry, 0.0)
        independent = np.where(level, gain * self._measurement, local_var)
        self._local_var = independent + gain**2 * common_var
        outside = scale * (common + self._local)
        std = np.abs(scale) * np.sqrt(
            self._measurement + independent + (1 - gain) ** 2 * common_var
        )
        if held.any():
            raw[held] = self._windows[-1][1, held]
            own[held] = self._windows[-1][0, held]
        # Match the diffusion innovations used by _responses, including
        # elapsed time across missed arrivals. Retain the full level in state.
        if moving.any():
            root = np.sqrt(self._age[moving])
            raw[moving] = excess[moving] / root
            scale[moving] *= root
        self._windows.append(np.stack([own, raw, scale]))
        self._last[observed] = y[observed]
        self._age[observed] = 0.0
        self._arrived |= observed
        self._pending_effect = np.where(observed, 0.0, own)
        return dict(
            expected_next=mean,
            pred_var=var,
            self_effect=own,
            innovation=innovation,
            outside_effect=outside,
            outside_std=std,
            outside_score=odds,
            channel_log_density=ll,
            log_density=float(ll[mask].mean()) if mask.any() else 0.0,
        )

    def observe(self, action: int, values: np.ndarray, dt: float) -> dict:
        a, y, t = self._action(action), self._values(values), _time(dt)
        if self._fitted:
            result = self._tick(a, y, t / self._period)
        else:
            zero = np.zeros(self.n_channels)
            result = dict(
                expected_next=self._last.copy(),
                pred_var=np.full_like(y, np.nan),
                innovation=y - self._last,
                log_density=0.0,
                channel_log_density=np.full_like(y, np.nan),
                self_effect=zero,
                outside_effect=zero.copy(),
                outside_std=zero.copy(),
                outside_score=0.0,
            )
            self._last[np.isfinite(y)] = y[np.isfinite(y)]
        self._record.append((a, t, y, self._regime))
        return result

    def _ready(self):
        if not self._fitted:
            raise ValueError("consolidate first")

    def predict_horizon(
        self,
        future_actions: Sequence[int],
        future_dts: Sequence[float],
        *,
        include_disturbance: bool = True,
        use_actions: bool = True,
    ):
        self._ready()
        mean = np.empty((len(future_actions), self.n_channels))
        var = np.empty_like(mean)
        trace, state, last = self._trace, self._state, self._last
        age = self._age.copy()
        elapsed = 0.0
        cross = np.zeros_like(self._H)
        for i, (a, dt) in enumerate(zip(future_actions, future_dts, strict=True)):
            t = _time(dt) / self._period
            trace, state = self._advance(trace, state, self._action(a), t, use_actions)
            age += t
            elapsed += t
            mean[i], var[i], _, scale = self._forecast(
                trace,
                state,
                last,
                age,
                t,
                self._pending_effect if not i else 0.0,
                include_disturbance,
                elapsed,
            )
            if i:
                var[i, self._rate] += var[i - 1, self._rate]
            if self.state_dim and include_disturbance:
                cross *= np.exp(-t / self._tau)
                load = self._H * (scale * self._rate)[:, None]
                var[i] += 2 * (cross * load).sum(1)
                cross += (load @ state[1]) @ state[1].T
            last = mean[i]
            age.fill(0.0)
        return mean, var

    def attribute_window(self, n_ticks: int, *, channel_indices: Sequence[int] | None = None):
        """Posterior for a sustained offset beyond ordinary fitted variability.

        Use the fitted temporal covariance and validation error of window
        means. The alternative adds an offset with the lived view's variance.
        Mixing the uncertainty in their common scale produces Student rather
        than Gaussian tails. Average marginal Bayes factors over the requested
        coordinates (equal prior odds), never multiply correlated readings.
        Deltas measure total excess in observation units. The odds ask whether
        that excess needs *ongoing* forcing beyond the pre-window carryover.
        """
        self._ready()
        if not 1 <= _index(n_ticks) <= len(self._windows):
            raise ValueError("window outside fitted regime")
        window = np.stack(self._windows[-n_ticks:])
        indices = (
            np.arange(self.n_channels)
            if channel_indices is None
            else np.unique([_index(j) for j in channel_indices])
        )
        if (
            indices.ndim != 1
            or not len(indices)
            or (indices < 0).any()
            or (indices >= self.n_channels).any()
        ):
            raise ValueError("invalid channel indices")
        raw = window[:, 1]
        mask = np.isfinite(raw)
        count = mask.sum(0)
        n = count.clip(min=1)
        power = self._H**2
        prior_var = self._noise + power.sum(1)
        sum_var = prior_var * n
        if self.state_dim:
            # Running lower triangle of the OU covariance of the sum.
            past = np.zeros_like(power)
            for (_, dt, _, _), live in zip(self._record[-n_ticks:], mask, strict=True):
                past *= np.exp(-(dt / self._period) / self._tau)
                sum_var += 2 * live * (power * past).sum(1)
                past += live[:, None]
        sampling = sum_var / n**2
        avg = np.nansum(raw, axis=0) / n
        # Estimate typical error robustly across all rolling windows. Count
        # only non-overlapping *prospective* windows for scale confidence.
        cal = self._calibration
        size = min(n_ticks, len(cal))

        def rolling(x):
            sums = np.vstack((np.zeros(self.n_channels), x.cumsum(0)))
            return sums[size:] - sums[:-size]

        arrivals = rolling(np.isfinite(cal))
        means = rolling(np.nan_to_num(cal)) / arrivals.clip(min=1)
        empirical = _robust_power(np.where(arrivals > 0, means, np.nan))
        sampling = np.maximum(sampling, empirical)
        df = 2 + np.isfinite(cal[len(cal) * 4 // 5 :]).sum(0) / n_ticks
        gain = self._offset_var / (self._offset_var + sampling)
        updated = df * sampling + avg**2 * sampling / (self._offset_var + sampling)
        delta = gain * avg
        std = np.sqrt(gain * updated / (df - 1))
        if len(self._windows) > n_ticks:
            # Propagate the last pre-window excess through the fitted modes.
            # Its own measurement uncertainty also enters the contrast.
            previous = self._windows[-n_ticks - 1][1]
            times = np.cumsum([dt / self._period for _, dt, _, _ in self._record[-n_ticks:]])
            keep = np.exp(-times[:, None] / self._poles) @ self._shares
            keep = np.where(
                self._rate | (self._local_decay == 0),
                0.0,
                (mask * keep).sum(0) / n + self._carry_share,
            )
            keep = np.where(np.isfinite(previous), keep, 0.0)
            avg -= keep * np.nan_to_num(previous)
            sampling += prior_var * keep**2
            if len(means) > 1:
                # For repeated readouts calibrate the same contrast being
                # judged. The window and preceding offset are correlated.
                contrast = means[1:] - keep * np.nan_to_num(cal[:-size])
                typical = _robust_power(np.where(arrivals[1:] > 0, contrast, np.nan))
                baseline = _robust_power(cal)
                independent = baseline * (np.minimum(1, self._stride / n) + keep**2)
                # Add finite-design uncertainty left by estimating the
                # driven response from a finite number of fresh arrivals.
                dof = np.count_nonzero(self._G, axis=(0, 1))
                pooled = np.maximum(typical, independent) + baseline * dof * self._stride / len(cal)
                sampling = np.where((self._stride > 1) & (pooled > 0), pooled, sampling)
            gain = self._offset_var / (self._offset_var + sampling)
            updated = df * sampling + avg**2 * sampling / (self._offset_var + sampling)
        log_bf = (
            (df + 1) * np.log1p(gain * avg**2 / updated) - np.log1p(self._offset_var / sampling)
        ) / 2
        live = indices[count[indices] > 0]
        odds = float(np.logaddexp.reduce(log_bf[live]) - math.log(len(live))) if len(live) else 0.0
        scale = (mask * window[:, 2]).sum(0) / n
        return dict(
            self_delta=window[:, 0].mean(0),
            outside_delta=scale * delta,
            outside_std=np.abs(scale) * std,
            outside_log_odds=odds,
            outside_prob=math.exp(-float(np.logaddexp(0.0, -odds))),
        )

    def choose_control_action(
        self,
        targets: Sequence[tuple[int, float, float]],
        remaining_steps: int,
        dt_step: float,
        *,
        include_disturbance: bool = True,
        horizon: int | None = None,
    ):
        """Replan after each arrival. Beam width equals action count, no terminal bonus."""
        self._ready()
        idx, lo, hi = zip(*targets, strict=True)
        idx = np.array([_index(i) for i in idx])
        lo, hi = np.array(lo), np.array(hi)
        if (
            (idx < 0).any()
            or (idx >= self.n_channels).any()
            or (lo > hi).any()
            or not (np.isfinite(lo) & np.isfinite(hi)).all()
        ):
            raise ValueError("invalid band")
        t = _time(dt_step) / self._period
        steps = _index(remaining_steps)
        if horizon is None:
            horizon = self._pulse
        steps = min(steps, _index(horizon))
        if steps < 1:
            raise ValueError("positive horizon required")
        act = self.n_actions
        trace = self._trace[None]
        step = -np.expm1(-t / self._poles[:, None])
        G = self._G[:, :, idx].reshape(len(self._poles) * act, len(idx))
        rate = self._rate[idx]
        unit = self._unit[idx]
        H = self._H[idx]
        last = self._last[None, idx]
        mean, L = self._state
        costs = np.zeros(1)
        first = np.arange(act)
        total_var = np.zeros(len(idx))
        cross = np.zeros_like(H)
        for depth in range(steps):
            if self.state_dim:
                mean, L = _prior((mean, L), t, self._tau)
            mu = self._bias[idx] + (
                H @ mean + self._carry((depth + 1) * t)[idx] if include_disturbance else 0.0
            )
            var = (
                self._measurement[idx]
                + self._local_prior((depth + 1) * t)[idx]
                + ((H @ L) ** 2).sum(1)
                if include_disturbance
                else self._noise[idx]
            )
            trace = (trace[:, None] * (1 - step) + step * self._input[:, None, :]).reshape(
                len(trace) * act, len(self._poles) * act
            )
            change = trace @ G
            scale = np.where(rate, t + (self._age[idx] if depth == 0 else 0.0), 1.0)
            origin = np.where(rate, np.repeat(last, act, axis=0), self._origin[idx])
            ys = origin + unit * (scale * mu + np.where(rate, t, 1.0) * change)
            if depth == 0:
                ys += np.where(rate, self._pending_effect[idx], 0.0)
            spread = np.where(rate & (self._local_decay[idx] == 0), scale, scale**2)
            total_var = var * spread + np.where(rate, total_var, 0.0)
            if self.state_dim and include_disturbance:
                cross *= np.exp(-t / self._tau)
                load = H * (scale * rate)[:, None]
                total_var += 2 * (cross * load).sum(1)
                cross += (load @ L) @ L.T
            sd = np.sqrt(total_var)
            loss = _band_loss((lo - ys) / np.abs(unit), sd) + _band_loss(
                (ys - hi) / np.abs(unit), sd
            )
            costs = np.repeat(costs, act) + t * loss.sum(1)
            if depth:
                first = np.repeat(first, act)
            keep = np.argsort(costs, kind="stable")[:act]
            costs, first, last = costs[keep], first[keep], ys[keep]
            trace = trace[keep].reshape(len(keep), len(self._poles), act)
        return int(first[0])

    def _bank(self, y, actions):
        # A dense contrast on intermittently missing channels would forfeit
        # almost every bet. Freeze support from completed exploration only.
        support = np.isfinite(y[len(y) * 4 // 5 :]).all(0) & self._G.any(axis=(0, 1))
        self._support = np.flatnonzero(support)
        self._accounts = []
        self._pulse = 1
        if not support.any():
            return
        # Maximize squared *elicited* contrast per tick, over observed durations.
        # An asymptotic gain can be huge but unattainable within this life.
        observed = np.unique(actions)
        modes = self._G[:, observed][:, :, support]
        modes -= modes.mean(axis=1, keepdims=True)
        starts = np.r_[0, np.flatnonzero(np.diff(actions)) + 1]
        runs = np.diff(np.r_[starts, len(actions)])
        lengths = np.arange(1, runs.max() + 1)
        response = -np.expm1(-lengths[:, None] / self._poles)
        # A level is read at the endpoint, a rate across the entire pulse.
        average = response.cumsum(0) / lengths[:, None]
        rate = self._rate[support]
        energy = np.zeros(len(lengths))
        for group, curve in ((rate, average), (~rate, response)):
            flat = modes[:, :, group].reshape(len(modes), -1)
            energy += ((curve @ (flat @ flat.T)) * curve).sum(1)
        # Estimate refresh from the distribution of intervals between
        # observed changes, weighting coordinates by attainable response.
        changes = np.diff(y[:, support], axis=0)
        periods = np.ones(support.sum())
        for i, row in enumerate(changes.T):
            intervals = np.diff(np.flatnonzero(np.isfinite(row) & (row != 0)))
            if len(intervals):
                periods[i] = np.median(intervals)
        impact = np.einsum("dl,lad->da", np.where(rate[:, None], average[-1], response[-1]), modes)
        order = periods.argsort()
        mass = (impact[order] ** 2).sum(1).cumsum()
        refresh = int(periods[order[np.searchsorted(mass, mass[-1] / 2)]])
        allowed = lengths[lengths >= min(refresh, lengths[-1])]
        self._pulse = int(allowed[np.argmax(energy[allowed - 1] / allowed)])
        j = self._pulse - 1
        pulse = np.where(rate[:, None], average[j], response[j])
        G = np.einsum("dl,lad->da", pulse, modes)
        U, s, Vt = np.linalg.svd(G, full_matrices=False)
        # Compare each direction against its own estimation noise. A strong
        # common trend must not set the noise floor for spatial contrasts.
        # Encode a direction in the already fitted response span, not in
        # ambient space. Adding more copies of the same response is free.
        floor = s[0] * max(G.shape) * _EPS
        if not s[0]:
            return
        # Participation ratio: charge the response's effective dimension,
        # rather than a whole parameter per numerical singular direction.
        power = (s / s[0]) ** 2
        spatial = power.sum() ** 2 / (power @ power)
        # Each run is one intervention. Weight the directional variance by
        # the empirical action distribution, including any imbalance once.
        run_ids = observed.searchsorted(actions[starts])
        errors = self._calibration[:, support]
        # A challenge measures a change over a pulse, not the absolute
        # background. Demand evidence above the independent noise floor too,
        # so cancellation between similar channels cannot create an axis.
        delta = errors[self._pulse :] - errors[: -self._pulse]
        nuisance = np.maximum(_robust_power(delta @ U), 2 * _robust_power(errors) @ (U**2))
        # Short holds only realize a fraction of a full pulse's evidence.
        # Weight by delivered response power relative to the chosen pulse.
        weights = np.minimum(1.0, energy[np.minimum(runs, self._pulse) - 1] / energy[j])
        exposure = weights.sum()
        # In twice-nat units, also encode the duration and singular vector
        # selected by the scan. Each nonconstant action contrast is eligible.
        cost = (spatial + len(observed) - 2) * math.log(len(runs))
        cost += 2 * math.log(len(allowed) * (len(observed) - 1))
        for strength, w, v, variance in zip(s, U.T, Vt, nuisance, strict=True):
            if strength <= floor:
                break
            coordinate = v[run_ids]
            center = np.average(coordinate, weights=weights)
            signal = strength**2 * np.average((coordinate - center) ** 2, weights=weights)
            gain = exposure * math.log1p(signal / max(variance, _EPS))
            if gain <= cost:
                continue
            # Fix SVD orientation and break numerical ties by index.
            tol = max(G.shape) * _EPS * s[0] / strength
            if v[np.argmax(np.abs(v) >= np.max(np.abs(v)) - tol)] < 0:
                v, w = -v, -w
            pair = [
                int(observed[np.argmax(v >= v.max() - tol)]),
                int(observed[np.argmax(v <= v.min() + tol)]),
            ]
            if pair[0] == pair[1]:
                continue
            scale = math.sqrt(float(w**2 @ self._noise[support]))
            self._accounts.append(
                dict(
                    pair=pair,
                    w=w,
                    scale=scale,
                    coeff=[np.zeros(1), np.zeros(1)],
                    e=[1.0, 1.0],
                    visits=0,
                    recent=(0.0, 0.0),
                )
            )

    def law_alarm_state(self):
        r = len(self._accounts)
        threshold = r / self.alpha
        peak = max((min(c["e"]) for c in self._accounts), default=0.0)
        return dict(
            alarm=bool(r and peak >= threshold),
            max_e_value=peak,
            threshold=threshold,
            certified_axes=sum(max(c["e"]) >= threshold for c in self._accounts),
            reversed_axes=sum(min(c["e"]) >= threshold for c in self._accounts),
            challenges_seen=self._seen,
        )

    def propose_challenge(self, rng: np.random.Generator):
        if self._pending is not None:
            raise ValueError("outstanding challenge")
        if not self._accounts:
            return {"valid": False, "reason": "no_usable_axis"}
        k = int(
            _next_axes(
                np.array([c["visits"] for c in self._accounts]),
                np.array([c["e"] for c in self._accounts]),
                len(self._accounts) / self.alpha,
                np.array([c["recent"] for c in self._accounts]),
            )
        )
        account = self._accounts[k]
        idx = self._support
        # Level projections use the endpoint. Change projections use the
        # pulse-average change, in units of the nominal sampling period.
        offset = np.where(self._rate[idx], self._last[idx], self._origin[idx])
        unit = self._unit[idx] * np.where(self._rate[idx], self._pulse, 1)
        projection = account["w"] / unit
        # A challenge deliberately questions the current action model.
        # Propagate the measured starting discrepancy with the fitted
        # response decay, rather than treating it as a persistent new input.
        keep = np.exp(-self._pulse / self._poles) @ self._shares[:, idx]
        last_error = np.nan_to_num(self._windows[-1][1, idx])
        carried = np.where(self._local_decay[idx] == 0, self._local[idx], keep * last_error)
        baseline = float((carried * ~self._rate[idx]) @ account["w"])
        for a in account["pair"]:
            end = self.predict_horizon(
                [a] * self._pulse, [self._period] * self._pulse, include_disturbance=False
            )[0][-1]
            baseline += float((end[idx] - offset) @ projection) / 2
        sign = int(rng.choice((-1, 1)))
        action = account["pair"][int(sign < 0)]
        challenge = dict(
            axis=k, sign=sign, actions=(action,) * self._pulse, baseline=baseline, trial=self._seen
        )
        self._pending = (challenge.copy(), offset, projection, len(self._record))
        return challenge

    def score_challenge(self, challenge: dict, post_values: np.ndarray):
        if self._pending is None or challenge != self._pending[0]:
            raise ValueError("stale or mismatched challenge")
        data = np.asarray(post_values, dtype=float)
        y = self._values(data[-1] if data.ndim == 2 else data)[self._support]
        _, offset, projection, start = self._pending
        # A caller may supply the endpoint directly. If ticks were streamed
        # during this challenge, they must be exactly the assigned sequence.
        if (
            len(self._record) > start
            and tuple(row[0] for row in self._record[start:]) != challenge["actions"]
        ):
            raise ValueError("the recorded intervention differs from its assignment")
        k = challenge["axis"]
        c = self._accounts[k]
        missing = not np.isfinite(y).all()
        if missing:
            x = score = 0.0
            wagers = (-1.0, -1.0)  # worst case in both directions, even if assignment caused loss
        else:
            x = float(challenge["sign"] * ((y - offset) @ projection - challenge["baseline"]))
            score = x / math.hypot(x, c["scale"])
            wagers = (score, -score)
        for j, q in enumerate(wagers):
            if c["e"][j] < len(self._accounts) / self.alpha:
                coeff, capital = _bet(c["coeff"][j], q)
                c["coeff"][j] = coeff
                c["e"][j] = float(capital)
        c["visits"] += 1
        c["recent"] = wagers
        self._seen += 1
        self._pending = None
        return dict(
            axis=k,
            x=x,
            score=score,
            missing=missing,
            e_pos=c["e"][0],
            e_neg=c["e"][1],
            e_value=min(c["e"]),
            **self.law_alarm_state(),
        )

    def _snapshot(self):
        arrays = {}

        def encode(v):
            if isinstance(v, np.ndarray):
                key = f"a{len(arrays)}"
                arrays[key] = v
                return {"array": key}
            if isinstance(v, tuple):
                return {"tuple": [encode(x) for x in v]}
            if isinstance(v, list):
                return [encode(x) for x in v]
            if isinstance(v, dict):
                return {k: encode(v[k]) for k in sorted(v)}
            return v

        meta = {k: v for k, v in vars(self).items() if k not in ("_record", "_windows")}
        if self._record:
            meta["_record"] = tuple(map(np.asarray, zip(*self._record, strict=True)))
        meta["_windows"] = np.asarray(self._windows)
        raw = json.dumps(
            encode(meta), sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
        arrays["metadata"] = np.frombuffer(raw, dtype=np.uint8)
        return arrays

    def digest(self):
        h = hashlib.sha256()
        for key, x in self._snapshot().items():
            h.update(str((key, x.dtype.str, x.shape)).encode())
            h.update(x.tobytes())
        return h.hexdigest()

    def save(self, path):
        path = Path(path)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                np.savez(tmp, **self._snapshot())
                tmp.flush()
                os.fsync(tmp.fileno())
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as data:

            def decode(obj):
                if set(obj) == {"array"}:
                    return data[obj["array"]]
                if set(obj) == {"tuple"}:
                    return tuple(obj["tuple"])
                return obj

            meta = json.loads(data["metadata"].tobytes(), object_hook=decode)
        m = cls(meta["n_actions"], meta["n_channels"])
        m.__dict__.update(meta)
        m._windows = list(m._windows)
        m._record = [(int(a), float(t), y, int(g)) for a, t, y, g in zip(*m._record, strict=True)]
        return m
