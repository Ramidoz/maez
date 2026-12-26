# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Resolution of the unchanged lane 09 TEST_ONLY paired comparisons."""

import pytest

from scripts.experiments import recognition_bridge as bridge
from scripts.experiments.recognition_sign_flip_resolution import _unit_control, run_test_only


@pytest.fixture(scope="module")
def report():
    return run_test_only()


def test_nonrejection_is_structurally_unavoidable_even_under_perfect_alignment(report):
    assert "resolution" in report, "Holm decisions alone do not show attainable p-values"
    for rule, floor in (
        ("owner_back_reference", 0.125),
        ("held_out_future", 0.125),
        ("pooled", 0.0078125),
    ):
        family = report["resolution"][rule]
        assert family["untied_floor"] == floor
        assert family["any_rejection_possible"] is False


def test_per_arm_ties_use_dense_paired_differences_and_the_original_family(report):
    assert report["mode"] == "TEST_ONLY" and report["e2"] == "BLOCKED_E1_UNMET"
    assert report["family_size"] == 8
    assert report["alpha"] == 0.05 and report["first_step"] == 0.00625
    assert report["minimum_nonzero_pairs"] == 9
    families = report["resolution"]
    # All four easy lexical cues hit. One matched dense hit breaks the tie
    # on that pair, leaving only one effective sign and a two-sided floor of 1.
    easy = families["owner_back_reference"]["comparisons"]["lexical"]
    assert easy["ties"] == 3 and easy["floor"] == 1
    assert min(row["floor"] for row in families["pooled"]["comparisons"].values()) == 0.03125
    for rule, family in families.items():
        assert family["n"] == (8 if rule == "pooled" else 4)
        assert set(family["comparisons"]) == bridge.ARMS - {"dense_proxy"}
        for row in family["comparisons"].values():
            m = family["n"] - row["ties"]
            assert row["floor"] == min(1, 2 ** (1 - m))
            assert report["first_step"] < row["floor"] <= row["observed_p"] <= 1
            assert not row["holm_reject"]


def test_separate_positive_and_balanced_null_use_the_unchanged_holm_path(monkeypatch):
    calls = []
    original = bridge.recognition.holm_bonferroni

    def record(pvalues, *, alpha):
        calls.append((pvalues, alpha))
        return original(pvalues, alpha=alpha)

    monkeypatch.setattr(bridge.recognition, "holm_bonferroni", record)
    controls = run_test_only()["synthetic_math_only"]
    positive, null = controls["positive"], controls["balanced_null"]
    assert positive["n"] == null["n"] == 10
    assert positive["ties"] == 1 and positive["difference"] == 0.9
    assert positive["p"] == 2 / 512 and positive["ci95"][0] > 0
    assert positive["holm_reject"] and positive["family_rejections"] == 1
    assert null["ties"] == 0 and null["difference"] == 0
    assert null["p"] == 1 and null["ci95"][0] <= 0 <= null["ci95"][1]
    assert not null["holm_reject"] and null["family_rejections"] == 0
    assert len(calls) == 9  # three families each for original, positive and null
    # The balanced null must cancel within both mathematical strata too.
    assert all(set(p.values()) == {1.0} for p, _ in calls[-3:])
    assert all(set(p) == bridge.ARMS - {"dense_proxy"} and a == 0.05 for p, a in calls)


@pytest.mark.parametrize(
    "signs, floor",
    [
        ([1] * 8 + [0, 0], 2 / 256),
        ([-1] * 8 + [0, 0], 2 / 256),
        ([0] * 10, 1),
    ],
)
def test_one_more_tie_closes_the_gate_and_all_ties_have_unit_p(signs, floor):
    row = _unit_control(signs)
    assert row["p"] == floor and row["family_rejections"] == 0
    assert not row["holm_reject"]
