"""E1 count-table refold and post-stop diagnostics (§§6,9,11). No model or live state."""

from __future__ import annotations

import heapq
import math
import random
from collections import Counter, defaultdict
from dataclasses import replace
from statistics import fmean

from scripts.experiments.e1_evidence import CLASSES, situations

ARMS = ("S0", "S1")
BASELINES = ("marginal", "action_only", "repeat_last")
METRICS = ("log_loss", "brier")
BOOTSTRAPS = 2000
PERMUTATIONS = 1000
SEED = 20260913


def _laplace(counts):
    total = counts.total() + len(CLASSES)
    return [(counts[c] + 1) / total for c in CLASSES]


class CountTable:
    """Historical family frequencies seed S0. Only observed contexts seed S1."""

    def __init__(self, training):
        self.families = defaultdict(Counter)
        self.cells = defaultdict(Counter)
        self.last = {}
        counts = Counter(t.outcome for t in training)
        self.marginal = [counts[c] / len(training) for c in CLASSES]
        self.ends = {}
        for t, prior in situations(training):
            self._add(t, prior)

    def _add(self, t, prior, label=None):
        """Count the outcome, or `label` in its place. The next situation always holds the true one."""
        counted = label or t.outcome
        self.families[t.action][counted] += 1
        if prior:
            self.cells[t.action, t.target, prior][counted] += 1
        self.last[t.action] = None if self.ends.get(t.action) == t.end else t.outcome
        self.ends[t.action] = t.end

    def predict(self, action, target):
        prior = self.last.get(action)
        if not prior:
            return None
        family = _laplace(self.families[action])
        return {
            "S0": family,
            "S1": _laplace(self.cells.get((action, target, prior), Counter())),
            "marginal": self.marginal.copy(),  # frozen historical frequencies
            "action_only": family.copy(),
            "repeat_last": [0.85 if c == prior else 0.05 for c in CLASSES],
        }

    def update(self, t):
        self._add(t, self.last[t.action])


def losses(predictions, outcome):
    actual = CLASSES.index(outcome)
    return {
        name: [
            -math.log(max(1e-6, p[actual])),
            sum((v - (i == actual)) ** 2 for i, v in enumerate(p)),
        ]
        for name, p in predictions.items()
    }


def _ece(observations, name):
    bins = [0.0] * 10
    for t, predictions in observations:
        p = predictions[name]
        confidence = max(p)
        correct = CLASSES[p.index(confidence)] == t.outcome
        bins[min(9, int(confidence * 10))] += confidence - correct
    return sum(map(abs, bins)) / len(observations)


def _paired(deltas):
    # Resample row indices, shared across arms, baselines and both primary metrics.
    rng = random.Random(SEED)
    n = len(deltas)
    means = sorted(fmean(rng.choices(deltas, k=n)) for _ in range(BOOTSTRAPS))
    tail = BOOTSTRAPS // 40
    return {"mean": fmean(deltas), "ci95": [means[tail], means[-tail - 1]]}


def metrics(observations):
    scored = [losses(predictions, t.outcome) for t, predictions in observations]
    summary = {}
    for name in ARMS + BASELINES:
        summary[name] = {
            metric: fmean(row[name][i] for row in scored) for i, metric in enumerate(METRICS)
        }
        summary[name]["ece10"] = _ece(observations, name)
    paired = {}
    for arm in ARMS:
        paired[arm] = {
            base: {
                metric: _paired([r[arm][i] - r[base][i] for r in scored])
                for i, metric in enumerate(METRICS)
            }
            for base in BASELINES
        }
    return {"n": len(scored), "predictors": summary, "arm_minus_baseline": paired}


def _control(training, evaluation, labels=None):
    """Counterfactual diagnostics only. Never manufacture primary predictions.

    From each evaluation row the table learns its entry in `labels` instead of its true outcome.
    """
    table = CountTable(training)
    differences = {base: [[], []] for base in BASELINES}
    # A reflected historical interval can overlap another one. Keep its
    # original cell, but withhold its label until strictly after completion.
    pending = []
    rows = zip(evaluation, labels or [t.outcome for t in evaluation], strict=True)
    for index, (t, label) in enumerate(sorted(rows, key=lambda row: row[0].start)):
        while pending and pending[0][0] < t.start:
            _, _, completed, learned, prior = heapq.heappop(pending)
            table._add(completed, prior, learned)
        prediction = table.predict(t.action, t.target)
        if prediction is None:
            continue
        scored = losses(prediction, t.outcome)
        for base in BASELINES:
            for i in range(2):
                differences[base][i].append(scored["S1"][i] - scored[base][i])
        heapq.heappush(pending, (t.end, index, t, label, table.last[t.action]))
    return {
        "n": len(differences["action_only"][0]),
        "S1_minus_baseline": {
            name: {
                metric: fmean(values) if values else None
                for metric, values in zip(METRICS, columns, strict=True)
            }
            for name, columns in differences.items()
        },
    }


def controls(training, holdout):
    """Shuffle labels within family and refold last-outcome features.

    The later labels are shuffled too. From the true ones the table would learn the
    relationship again that the shuffle removed, and without any it could not show
    that frequencies alone explain a gain (§11). For reversal reflect both endpoints
    so the same strict previous-completion rule applies.
    """
    rng = random.Random(SEED)

    def shuffled(rows):
        buckets = defaultdict(list)
        for t in rows:
            buckets[t.action].append(t.outcome)
        for labels in buckets.values():
            rng.shuffle(labels)
        labels_by_action = {a: iter(labels) for a, labels in buckets.items()}
        return [next(labels_by_action[t.action]) for t in rows]

    draws = []
    for _ in range(PERMUTATIONS):
        history = [replace(t, outcome=o) for t, o in zip(training, shuffled(training), strict=True)]
        draws.append(_control(history, holdout, shuffled(holdout))["S1_minus_baseline"]["action_only"])

    def reverse(rows):
        return sorted(
            (replace(t, start=-t.end, end=-t.start) for t in rows), key=lambda t: (t.end, t.root)
        )

    reversal = _control(reverse(holdout), reverse(training))
    reversal["interpretation"] = (
        "UNAVAILABLE"
        if not reversal["n"]
        else "STATIONARITY"
        if all(
            value < 0
            for metrics in reversal["S1_minus_baseline"].values()
            for value in metrics.values()
        )
        else "NO_ALL_BASELINE_GAIN"
    )
    return {
        "seed": SEED,
        "shuffle_within_family": {
            "draws": len(draws),
            "mean_S1_minus_action_only": {m: fmean(d[m] for d in draws) for m in METRICS},
            "beats_action_only_both": sum(all(d[m] < 0 for m in METRICS) for d in draws),
        },
        "time_reversal": reversal,
    }


def evaluate(training, observations):
    grouped = defaultdict(list)
    for t, predictions in observations:
        grouped[t.action].append((t, predictions))
    overall = metrics(observations)
    return {
        "bootstrap_draws": BOOTSTRAPS,
        "overall": overall,
        "per_family": {a: metrics(group) for a, group in grouped.items()},
        "beats_all_three_on_both_means": {
            arm: all(
                d["mean"] < 0
                for base in overall["arm_minus_baseline"][arm].values()
                for d in base.values()
            )
            for arm in ARMS
        },
        "controls": controls(training, [t for t, _ in observations]),
    }
