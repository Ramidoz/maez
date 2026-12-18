"""Bidirectional numerical probes. No vocabulary, language model or Maez imports."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import comb

import numpy as np


def _array(x, ndim):
    a = np.asarray(x, dtype=np.float64)
    if a.ndim != ndim or a.size == 0 or not np.isfinite(a).all():
        raise ValueError("expected a nonempty finite numeric array of the requested rank")
    return a


@dataclass(frozen=True, init=False)
class ExperienceIngredients:
    """Ordered, unnamed, commensurate coordinates supplied by the tissue."""

    rows: np.ndarray

    def __init__(self, expectation, discrepancy, response):
        rows = np.stack([_array(x, 1) for x in (expectation, discrepancy, response)])
        rows.flags.writeable = False
        object.__setattr__(self, "rows", rows)


@dataclass(frozen=True)
class BridgeEcho:
    """Copied, synchronized activation before the LM head, plus that head's output."""

    hidden: np.ndarray
    logits: np.ndarray

    def __post_init__(self):
        for row in (self.hidden, self.logits):
            if row.ndim != 1 or not row.size or not np.isfinite(row).all():
                raise ValueError("invalid model readback")


@dataclass(frozen=True)
class Choice:
    index: int | None
    resonance: tuple[float, ...]
    shifted_best: tuple[float, ...]


def _geometry(rows):
    """Centered linear kernel alignment compares shapes across unequal widths."""
    x = _array(rows, 2)
    x = x - x.mean(axis=0)
    gram = x @ x.T
    norm = np.linalg.norm(gram)
    return gram / norm if norm else np.zeros_like(gram)


def choose(state, traces):
    """Silent choice among *unsteered* unfoldings. Reflection-invariant, not a sign test.

    Compare even the null against its best candidate. A flat or ambiguous
    geometry cannot justify selecting an unfolding.
    """
    g = _geometry(state.rows)
    kernels = [_geometry(trace) for trace in traces]
    if any(k.shape != g.shape for k in kernels):
        raise ValueError("need an aligned activation for each ingredient")
    if not kernels:
        return Choice(None, (), ())
    scores = tuple(float(np.sum(g * k)) for k in kernels)
    shifted = tuple(
        max(float(np.sum(np.roll(g, (s, s), axis=(0, 1)) * k)) for k in kernels)
        for s in range(1, len(g))
    )
    best = max(scores)
    winner = scores.index(best) if scores.count(best) == 1 and best > max(shifted) else None
    return Choice(winner, scores, shifted)


def rms(rows):
    return float(np.sqrt(np.mean(np.square(_array(rows, 2)))))


class Translator:
    """Fixed anonymous basis. Soft tokens are convex combinations of real GGUF rows.

    The two sides of each coordinate share a scale. No words, labels, semantic
    prompts or hidden activations are used to choose or fit the anchor rows.
    """

    def __init__(self, anchors):
        self.anchors = _array(anchors, 2).copy()
        if len(self.anchors) % 2:
            raise ValueError("need one pair of token rows per coordinate")
        self.center = self.anchors.mean(axis=0)
        self.gain = 1.0

    @classmethod
    def match_rms(cls, anchors, support, residual_rms):
        """One gain from anonymous demonstrations only. Preserve relative intensities."""
        tr = cls(anchors)
        scale = rms(np.vstack([tr.recipe(x, "cvec") for x in support]))
        if not scale or not np.isfinite(residual_rms) or residual_rms <= 0:
            raise ValueError("degenerate RMS calibration")
        tr.gain = float(residual_rms / scale)
        return tr

    def _weights(self, state, corrective):
        rows = state.rows
        if rows.shape[1] * 2 != len(self.anchors):
            raise ValueError("ingredient and anchor widths differ")
        # Repeat the whole pattern. No computed target or derived label in the nudge.
        if corrective:
            rows = np.concatenate([rows, rows])
        signed = np.concatenate([rows, -rows], axis=1)
        weights = np.exp(signed - signed.max(axis=1, keepdims=True))
        weights /= weights.sum(axis=1, keepdims=True)
        return weights

    def encode(self, state, *, corrective=False):
        return self._weights(state, corrective) @ self.anchors

    def recipe(self, state, route, *, corrective=False):
        if route == "embd":
            return self.encode(state, corrective=corrective)
        if route == "cvec":
            return (self._weights(state, corrective) @ (self.anchors - self.center)) * self.gain
        raise ValueError("unknown route")

    def evoke(self, model, prompt, state, route, *, corrective=False):
        return model.probe(prompt, **{route: self.recipe(state, route, corrective=corrective)})


def sign_tail(values):
    """One-sided exact sign test, conditional on non-ties and fair independent signs."""
    x = _array(values, 1)
    n = np.count_nonzero(x)
    wins = np.count_nonzero(x > 0)
    return sum(comb(n, i) for i in range(wins, n + 1)) / (2**n)


def swap_tail(actual, swapped):
    """Exact upper tail on discrete accuracies under within-pair exchangeability.

    Swap both codebooks together per independent pair. Each outside-alphabet
    prediction remains wrong in either assignment. Accumulate equal sums once.
    """
    scores = Counter({0: 1})
    for a, b in zip(actual, swapped, strict=True):
        totals = Counter()
        for score, count in scores.items():
            totals[score + a] += count
            totals[score + b] += count
        scores = totals
    observed = sum(actual)
    return sum(n for score, n in scores.items() if score >= observed) / scores.total()


def mapping_score(odds, greedy, symbols):
    """Each independent pair appears in both orientations under both codebooks.

    Odds are raw logit(first symbol) minus logit(second symbol). A mapping
    swap must reverse the response to the same two inputs. Count a tied
    forced decision as half, an out-of-alphabet greedy token as incorrect.
    """
    x, top = _array(odds, 3), np.asarray(greedy)
    if x.shape != top.shape or x.shape[::2] != (2, 2) or len(set(symbols)) != 2:
        raise ValueError("expected two mappings by pairs by two orders")
    polarity = np.array([[1, -1], [-1, 1]])[:, None, :]
    forced = (1 + np.sign(x) * polarity) / 2
    by_pair = forced.mean(axis=(0, 2))
    expected = np.where(polarity > 0, *symbols)
    greedy_pair = (top == expected).mean(axis=(0, 2))
    reversed_pair = (top == expected[..., ::-1]).mean(axis=(0, 2))
    # Within each mapping compare the same two queries. Remove any fixed
    # order preference by contrasting those differences across mappings.
    signed = (x * polarity).sum(axis=2)
    interaction = signed.mean(axis=0)
    return {
        "pairs": len(interaction),
        "log_odds": x.tolist(),
        "greedy_token_ids": top.tolist(),
        "signed_log_odds_deltas": signed.tolist(),
        "preferred_sign_pairs": (signed > 0).sum(axis=1).tolist(),
        "both_mappings_preferred": int(np.all(signed > 0, axis=0).sum()),
        "pair_deltas": interaction.tolist(),
        "mean_log_odds_delta": float(interaction.mean()),
        "preference_p": sign_tail(interaction),
        "forced_accuracy": float(by_pair.mean()),
        "forced_pair_accuracy": by_pair.tolist(),
        "forced_p": sign_tail(2 * by_pair - 1),
        "forced_swap_p": swap_tail(by_pair, 1 - by_pair),
        "forced_ties": int(np.count_nonzero(x == 0)),
        "greedy_symbol_count": int(np.isin(top, symbols).sum()),
        "greedy_accuracy": float(greedy_pair.mean()),
        "greedy_swap_p": swap_tail(greedy_pair, reversed_pair),
        "avaktavya": bool(np.all(signed == 0)),
    }


@dataclass(frozen=True)
class Readback:
    """One frozen minimum-norm probe, calibrated before any held-out questions."""

    center: np.ndarray
    prior: np.ndarray
    matrix: np.ndarray

    @classmethod
    def fit(cls, hidden, targets):
        x, y = _array(hidden, 2), _array(targets, 2)
        if len(x) != len(y):
            raise ValueError("unpaired calibration")
        center, prior = x.mean(axis=0), y.mean(axis=0)
        w = np.linalg.lstsq(x - center, y - prior, rcond=None)[0]
        return cls(center, prior, w)

    def predict(self, hidden):
        return (_array(hidden, 2) - self.center) @ self.matrix + self.prior


@dataclass(frozen=True)
class Survival:
    mse: float
    prior_mse: float
    best_shift_mse: float | None
    rank: int
    shifts: int
    avaktavya: bool


def survival(targets, predictions, prior):
    """Strict empirical ordering. All coordinates shift together. No p-value claim."""
    y, p, base = _array(targets, 2), _array(predictions, 2), _array(prior, 1)
    if p.shape != y.shape or base.shape != y.shape[1:]:
        raise ValueError("incompatible observations")
    baseline = float(np.mean(np.square(y - base)))

    # Sort before summing to make equal multisets exact ties regardless of order.
    def error(shift):
        return float(np.mean(np.sort(np.square(p - np.roll(y, shift, axis=0)).ravel())))

    observed = error(0)
    controls = [error(s) for s in range(1, len(y))]
    rank = 1 + sum(v <= observed for v in controls)
    absent = not controls or rank != 1 or observed >= baseline
    return Survival(observed, baseline, min(controls, default=None), rank, len(y), absent)


@dataclass(frozen=True)
class BridgeVerdict:
    distinction: Survival
    surprise: Survival
    unsayable_pairs: tuple[int, ...]
    avaktavya: bool


def judge(targets, predictions, prior):
    """Rows in adjacent counterbalanced pairs, final coordinate = surprise magnitude.

    A pair must preserve its signed difference. Keeping a large distance
    with the wrong orientation counts against the bridge.
    """
    y, p, base = _array(targets, 2), _array(predictions, 2), _array(prior, 1)
    if y.shape != p.shape or len(y) % 2 or y.shape[1] < 2:
        raise ValueError("need paired observations, distinction and magnitude")

    # The independent sampling unit is the complete pair. Never shift the
    # second half of one pair onto the first half of its neighbor.
    def paired(columns):
        def group(a):
            return a[:, columns].reshape(len(y) // 2, -1)

        return survival(group(y), group(p), np.tile(base[columns], 2))

    signal = paired(slice(None, -1))
    magnitude = paired(slice(-1, None))

    def contrast(a):
        return a[::2, :-1] - a[1::2, :-1]

    failures = tuple(np.flatnonzero((contrast(y) * contrast(p)).sum(axis=1) <= 0).tolist())
    abstain = signal.avaktavya or magnitude.avaktavya or bool(failures)
    return BridgeVerdict(signal, magnitude, failures, abstain)
