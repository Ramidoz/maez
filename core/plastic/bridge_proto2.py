"""Standalone forward-only tissue bridge. No tokenizer, sensor vocabulary or target
generator here. Calibration pairs outcomes to tissue, then the measured response
of the frozen model supplies the basis for expression. This *is* supervision of
the small translator. It is not unsupervised discovery of the outcome semantics.
"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np


def _unit(x):
    norm = np.linalg.norm(x, axis=-1, keepdims=True)
    return np.divide(x, norm, out=np.zeros_like(x), where=norm > 0)


def features(traces):
    """Joint signature of two past strokes. Remove static levels, keep time order.

    Reverse both strokes and their interaction is unchanged. No labels, group
    means or other test examples are needed to encode one example.
    """
    a = np.asarray(traces, dtype=np.float64)
    if a.ndim < 4 or a.shape[-4] != 2 or not np.isfinite(a).all():
        raise ValueError("expected two finite time x ingredient x channel sequences")
    odd = a - a[..., ::-1, :, :]
    x = _unit(odd.reshape(*a.shape[:-3], -1))
    return (x[..., 0, :, None] * x[..., 1, None, :]).reshape(*a.shape[:-4], -1)


@dataclass(frozen=True)
class Pairing:
    """One cross-moment readout. Scale continuous confidence by fit residual energy."""

    axis: np.ndarray
    variance: float

    @classmethod
    def fit(cls, x, outcomes):
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(outcomes, dtype=np.float64)
        if x.shape[:-1] != y.shape or not np.all(np.abs(y) == 1) or y.sum() != 0:
            raise ValueError("expected aligned, balanced binary experience")
        axis = (x.reshape(y.size, -1).T @ y.ravel()) / y.size
        projection = x @ axis
        energy = np.mean(projection**2)
        if energy:
            axis *= np.mean(projection * y) / energy
        return cls(axis, float(np.mean((x @ axis - y) ** 2)))

    def project(self, x):
        s = x @ self.axis
        scale = np.sqrt(s * s + self.variance)
        return np.divide(s, scale, out=np.zeros_like(s), where=scale > 0)


def noise_tail(scores, calibration):
    """Conservative finite-sample upper rank vs independent noise. Include ties."""
    ref = np.sort(np.abs(np.ravel(calibration)))
    if not len(ref) or not np.isfinite(ref).all() or not np.isfinite(scores).all():
        raise ValueError("expected finite noise calibration and scores")
    return (1 + len(ref) - np.searchsorted(ref, np.abs(scores))) / (len(ref) + 1)


def axes(rows, k):
    """Top unlabelled native principal directions, orthonormal in native units."""
    a = np.asarray(rows, dtype=np.float64)
    a = a - a.mean(axis=0)
    _, singular, vt = np.linalg.svd(a, full_matrices=False)
    if (
        not 0 < k <= len(singular)
        or singular[k - 1] <= singular[0] * max(a.shape) * np.finfo(a.dtype).eps
    ):
        raise ValueError("insufficient independent native variation")
    return vt[:k].copy()


def log_prob(logits, ids):
    a = np.asarray(logits, dtype=np.float64)
    a = a - a.max()
    return a[ids] - np.log(np.exp(a).sum())


def margins(logits, symbols):
    """Each candidate versus its strongest full-vocabulary rival."""
    a = np.asarray(logits, dtype=float)
    largest = np.partition(a, -2, axis=-1)[..., -2:]
    chosen = a[..., list(symbols)]
    return chosen - np.where(chosen == largest[..., 1:], largest[..., :1], largest[..., 1:])


@dataclass(frozen=True)
class Response:
    logits: np.ndarray
    hidden: np.ndarray
    log_probability: np.ndarray
    neutral: np.ndarray
    probes: np.ndarray


def babble(read, k, symbols):
    """Central secants in RMS units. Measure both logits, full hidden and
    full-vocabulary log probabilities. The latter penalize unrelated tokens."""
    ids = list(symbols)
    origin = margins(read(np.zeros(k)).logits, ids)
    step = 1 / np.sqrt(k)
    probes = []
    for unit in np.eye(k):
        ends = []
        for delta in (unit * step, -unit * step):
            echo = read(delta)
            ends.append(
                (
                    echo.logits[ids].astype(float),
                    echo.hidden.astype(float),
                    log_prob(echo.logits, ids),
                    margins(echo.logits, ids),
                )
            )
        probes.append(ends)
    raw, hidden, probs = (np.array([[p[i] for p in pair] for pair in probes]) for i in range(3))

    def derivative(values):
        return (values[:, 0] - values[:, 1]) / (2 * step)

    gaps = np.array([[p[-1] for p in pair] for pair in probes])
    return Response(derivative(raw), derivative(hidden), derivative(probs), origin, gaps)


def calibrate(readers, k, symbols):
    """Find two endpoints on *training prompts only*. Try the shared log-odds
    direction, each symbol's own log-probability direction and the measured
    axes. Maximize worst-prompt greedy margin inside one measured RMS.
    If both optima coincide, maximize the smaller cross-prompt separation
    of the two symbols' relative greedy margins. Never invent a distinction.
    No generated words, calibration labels or held-out prompts enter PCA.
    """
    responses = [babble(read, k, symbols) for read in readers]
    jac = np.stack([s.logits for s in responses])
    h = np.concatenate([s.hidden for s in responses], axis=-1)
    gradient = np.mean([s.log_probability for s in responses], axis=0)
    gap = (jac[:, :, 0] - jac[:, :, 1]).mean(axis=0)
    # One origin and the actual +/- pokes already measured by babbling.
    points = [np.zeros(k), *np.stack([np.eye(k), -np.eye(k)], axis=1).reshape(-1, k) / np.sqrt(k)]
    scores = [
        np.stack([s.neutral for s in responses]),
        *np.stack([s.probes.reshape(-1, 2) for s in responses], axis=1),
    ]
    for direction in _unit(np.stack([gap, -gap, *gradient.T])):
        for radius in np.linspace(1 / np.sqrt(k), 1, int(np.ceil(np.sqrt(k)))):
            point = radius * direction
            points.append(point)
            scores.append(np.stack([margins(read(point).logits, symbols) for read in readers]))
    lp = np.stack(scores)
    winners = lp.min(axis=1).argmax(axis=0)
    if winners[0] == winners[1]:
        relative = lp[:, :, 0] - lp[:, :, 1]
        separation = (relative[:, None, :] - relative[None, :, :]).min(axis=-1)
        winners = np.array(np.unravel_index(np.argmax(separation), separation.shape))
    code = np.stack(points)[winners]
    return code, dict(
        logit_jacobian=jac.tolist(),
        hidden_rank=int(np.linalg.matrix_rank(h)),
        hidden_gram=(h @ h.T).tolist(),
        endpoints=code.tolist(),
        rms_fractions=np.linalg.norm(code, axis=1).tolist(),
        neutral_margins=lp[0].tolist(),
        endpoint_margins=lp[winners].tolist(),
    )


def interpolate(code, strength):
    """Continuous rank-one map into the native subspace. No binary decision."""
    s = np.asarray(strength)[..., None]
    return code.mean(axis=0) + s * (code[0] - code[1]) / 2


def resonance(training, queries):
    """B. Contrast Direction-A hidden reactions to two completed alternatives.
    Estimate which way a novel wording points, never rely on candidate order.
    Identical alternatives give an exact tie.
    """

    def contrast(a):
        return _unit(a[:, 0].astype(float) - a[:, 1])

    return contrast(queries) @ contrast(training).mean(axis=0)


def hidden_choices(fit, labels, experienced, query, candidates, *, constant_hidden=False):
    """Weight the tissue classifier's support examples by hidden-contrast similarity.

    B assigns support phrasings independently of the trajectory. Each held
    phrasing shares one contrast across all queries, so tissue alone can
    determine every choice. A positive score favors the first candidate.
    """

    def contrast(pairs):
        if constant_hidden:
            # The same unit contrast on both sides makes every cosine one.
            # Setting both raw alternatives equal would instead force ties.
            fixed = np.zeros_like(pairs[:, 0], dtype=float)
            fixed[:, 0] = 1
            return fixed
        return _unit(pairs[:, 0].astype(float) - pairs[:, 1])

    training = contrast(experienced)
    if fit.shape[:-1] != labels.shape or len(training) != labels.size:
        raise ValueError("expected one hidden pair per lived example")
    similarity = contrast(candidates) @ training.T
    projected = fit.reshape(labels.size, -1).T @ (labels.ravel()[:, None] * similarity.T)
    return np.moveaxis(query @ projected / labels.size, -1, 0)
