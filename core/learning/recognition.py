# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""C1-a — recognition nomination anatomy and its measurement discipline.

    Recognition nominates. It does not deliver.

What causes something happening now to evoke a particular old interpretation,
without the substrate deciding what it means?

This module answers only the mechanical half. It nominates artifact
IDENTITIES with scores; it never returns candidate TEXT to anything
model-visible, and it imports no cognition. Inherited verbatim from C0:

    exhaustive SEARCH != exhaustive EXPOSURE

Discrimination, not raw hit rate, is the phenomenon:

    delta = (hit rate on the real cue) - (hit rate on a matched control cue)

A recognizer that nominates plausibly for everything has learned nothing.

Pre-registered at docs/superpowers/specs/2026-09-03-c1-recognition-PREREGISTRATION.md
(cafc360), case set frozen at 2401379, reporting rules at 67ba9d8.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable, Mapping


class LeakageRefused(ValueError):
    """A candidate at or after the corpus cutoff reached the pool.

    This is a stop, never a silent filter: a pool that can contain the
    future is a pool whose construction is not trusted, and quietly
    dropping the offending rows would hide that.
    """


@dataclass(frozen=True)
class Candidate:
    artifact_id: str
    ts: str
    text: str = ""          # stays inside the recognizer; never leaves in a Nomination


@dataclass(frozen=True)
class Nomination:
    artifact_id: str
    score: float
    rank: int
    has_revision_ancestry: bool = False

    def to_dict(self) -> dict:
        # Identity, score, rank and the R10 tripwire flag. Deliberately no
        # text, no document, and no rendered revision envelope.
        return {
            "artifact_id": self.artifact_id,
            "score": float(self.score),
            "rank": int(self.rank),
            "has_revision_ancestry": bool(self.has_revision_ancestry),
        }


def eligible_candidates(candidates: Iterable[Candidate], *, cutoff: str,
                        strict: bool = True) -> list:
    """Everything strictly before the cutoff. Refuses, never filters.

    The future may LABEL a case; it may never enter the candidate state.
    """
    cands = list(candidates)
    offenders = [c for c in cands if c.ts >= cutoff]
    if offenders and strict:
        raise LeakageRefused(
            f"{len(offenders)} candidate(s) at or after cutoff {cutoff}; "
            f"first={offenders[0].artifact_id}"
        )
    return [c for c in cands if c.ts < cutoff]


# ---------------------------------------------------------------- metrics

def delta(*, real_hits: int, control_hits: int, n: int) -> float:
    """Discrimination. Zero means the recognizer did the same thing for a
    matched control cue, however high its raw hit rate."""
    if n <= 0:
        return 0.0
    return (real_hits - control_hits) / n


def stratified_report(rows: Iterable[Mapping]) -> dict:
    """Each stratum separately AND pooled — the hard half is never buried."""
    rows = list(rows)
    out = {}
    for rule in ("owner_back_reference", "held_out_future"):
        sub = [r for r in rows if r.get("rule") == rule]
        out[rule] = _summary(sub)
    out["pooled"] = _summary(rows)
    return out


def _summary(sub: list) -> dict:
    n = len(sub)
    real = sum(1 for r in sub if r.get("real_hit"))
    ctrl = sum(1 for r in sub if r.get("control_hit"))
    return {
        "n": n,
        "real_hit_rate": (real / n) if n else 0.0,
        "control_hit_rate": (ctrl / n) if n else 0.0,
        "delta": delta(real_hits=real, control_hits=ctrl, n=n),
    }


def paired_bootstrap_ci(diffs, *, resamples: int = 10000, seed: int = 20260903,
                        alpha: float = 0.05):
    """95% CI on the mean paired difference, e.g. delta_X - delta_dense."""
    d = list(diffs)
    if not d:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(d)
    means = []
    for _ in range(resamples):
        means.append(sum(d[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    lo = means[int((alpha / 2) * resamples)]
    hi = means[min(resamples - 1, int((1 - alpha / 2) * resamples))]
    return (lo, hi)


def holm_bonferroni(pvalues: Mapping[str, float], *, alpha: float = 0.05) -> dict:
    """Step-down correction. With seven mechanisms one can lead by noise, so
    'X beat dense retrieval' is gated on the corrected decision, never on the
    largest observed delta."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    out = {}
    rejected_so_far = True
    for i, (name, p) in enumerate(items):
        threshold = alpha / (m - i)
        if rejected_so_far and p <= threshold:
            out[name] = True
        else:
            rejected_so_far = False
            out[name] = False
    return out
