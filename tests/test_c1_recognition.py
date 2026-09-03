# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""C1-a recognition bakeoff — contract, leakage gate, and metric discipline.

    Recognition nominates. It does not deliver.

Frozen at cafc360 / 2401379 / 67ba9d8. No candidate TEXT may reach a model
because of C1, and no future artifact may enter a recognizer's candidate set.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.learning.recognition import (
    Candidate,
    LeakageRefused,
    Nomination,
    delta,
    eligible_candidates,
    holm_bonferroni,
    paired_bootstrap_ci,
    stratified_report,
)

ROOT = Path(__file__).resolve().parents[1]


def _cands():
    return [
        Candidate(artifact_id="a" * 36, ts="2026-01-01T00:00:00+00:00", text="alpha beta"),
        Candidate(artifact_id="b" * 36, ts="2026-02-01T00:00:00+00:00", text="gamma"),
        Candidate(artifact_id="c" * 36, ts="2026-04-01T00:00:00+00:00", text="future thing"),
    ]


# ---------------- leakage gate ----------------

def test_candidates_at_or_after_the_cutoff_are_refused_not_filtered():
    """A future artifact reaching the pool is a stop, not something to quietly drop."""
    with pytest.raises(LeakageRefused):
        eligible_candidates(_cands(), cutoff="2026-03-01T00:00:00+00:00", strict=True)


def test_eligible_candidates_returns_only_the_past_when_the_pool_is_clean():
    got = eligible_candidates(_cands()[:2], cutoff="2026-03-01T00:00:00+00:00", strict=True)
    assert [c.artifact_id for c in got] == ["a" * 36, "b" * 36]


def test_a_candidate_exactly_at_the_cutoff_is_not_eligible():
    c = [Candidate(artifact_id="d" * 36, ts="2026-03-01T00:00:00+00:00", text="x")]
    with pytest.raises(LeakageRefused):
        eligible_candidates(c, cutoff="2026-03-01T00:00:00+00:00", strict=True)


# ---------------- nomination contract ----------------

def test_a_nomination_carries_identity_and_score_but_never_text():
    n = Nomination(artifact_id="a" * 36, score=0.5, rank=1, has_revision_ancestry=False)
    d = n.to_dict()
    assert set(d) == {"artifact_id", "score", "rank", "has_revision_ancestry"}
    assert "text" not in d and "document" not in d


def test_revision_ancestry_is_recorded_as_a_flag_not_an_envelope():
    n = Nomination(artifact_id="a" * 36, score=0.1, rank=1, has_revision_ancestry=True)
    assert n.to_dict()["has_revision_ancestry"] is True
    assert "revisions" not in n.to_dict() and "envelope" not in n.to_dict()


def test_no_recognizer_may_return_candidate_text_to_a_model():
    """AST: nothing in the module may pass candidate text into a chat/completion call."""
    src = (ROOT / "core/learning/recognition.py").read_text()
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    for f in ("llm_client", "brain_gateway", "brain_loop", "focused_cognition"):
        assert not any(f in m for m in imported), f"{f} imported by the recognition organ"


# ---------------- metrics ----------------

def test_delta_is_real_minus_control_hit_rate():
    assert delta(real_hits=8, control_hits=2, n=10) == pytest.approx(0.6)


def test_delta_of_zero_means_no_discrimination_however_high_the_hit_rate():
    assert delta(real_hits=10, control_hits=10, n=10) == 0.0


def test_report_gives_each_stratum_and_the_pool_separately():
    rows = [
        {"rule": "owner_back_reference", "real_hit": 1, "control_hit": 0},
        {"rule": "owner_back_reference", "real_hit": 1, "control_hit": 1},
        {"rule": "held_out_future", "real_hit": 0, "control_hit": 0},
        {"rule": "held_out_future", "real_hit": 1, "control_hit": 0},
    ]
    rep = stratified_report(rows)
    assert set(rep) == {"owner_back_reference", "held_out_future", "pooled"}
    assert rep["owner_back_reference"]["delta"] == pytest.approx(0.5)
    assert rep["held_out_future"]["delta"] == pytest.approx(0.5)
    assert rep["pooled"]["n"] == 4


def test_paired_bootstrap_ci_on_a_constant_difference_excludes_zero():
    lo, hi = paired_bootstrap_ci([0.4] * 40, resamples=2000, seed=1)
    assert lo > 0 and hi > 0


def test_paired_bootstrap_ci_on_symmetric_noise_covers_zero():
    lo, hi = paired_bootstrap_ci([0.5, -0.5] * 20, resamples=2000, seed=1)
    assert lo <= 0 <= hi


def test_holm_bonferroni_is_stricter_than_the_raw_threshold():
    decisions = holm_bonferroni({"x": 0.01, "y": 0.02, "z": 0.30}, alpha=0.05)
    assert decisions["x"] is True
    assert decisions["z"] is False


def test_holm_bonferroni_rejects_a_borderline_p_that_would_pass_uncorrected():
    decisions = holm_bonferroni({"a": 0.04, "b": 0.045, "c": 0.049,
                                 "d": 0.05, "e": 0.06, "f": 0.07}, alpha=0.05)
    assert decisions["a"] is False, "0.04 must not survive correction across six tests"
