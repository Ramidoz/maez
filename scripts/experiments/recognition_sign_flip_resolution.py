# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""TEST_ONLY resolution audit for the unchanged lane 09 sign-flip and Holm scorer.

A zero paired contrast doubles every sign count without changing the ratio.
With m nonzero contrasts, the two extreme sums occur under exactly two of
2**m assignments (one outcome if all tied). This resolution bound says
nothing about power or equivalence.
"""

import argparse
import json
from itertools import count

from scripts.experiments import recognition_bridge as bridge

ALPHA = 0.05  # Fixed in recognition_bridge._summarize
FAMILY = sorted(bridge.ARMS - {"dense_proxy"})
FIRST_STEP = ALPHA / len(FAMILY)
RULES = ("owner_back_reference", "held_out_future")


def _contrasts(case):
    # Aggregated hit rates lose the pairing. Recover it on the identical
    # validated inputs, then cross-check against the original scored result.
    real = bridge.nominate(case.prior, case.cue)
    control = bridge.nominate(case.prior, case.control)
    delta = {
        arm: (bridge._rank_of(real[arm], case.label.target) is not None)
        - (bridge._rank_of(control[arm], case.label.target) is not None)
        for arm in bridge.ARMS
    }
    return {arm: delta[arm] - delta["dense_proxy"] for arm in FAMILY}


def _resolution():
    cases = bridge.fixtures()
    scores = bridge.evaluate(cases)
    rows = [(case.rule, _contrasts(case)) for case in cases]
    result = {}
    for rule in (*RULES, "pooled"):
        subset = [row for group, row in rows if rule == "pooled" or group == rule]
        n = len(subset)
        best = bridge.paired_p([1] * n)
        comparisons = {}
        for arm in FAMILY:
            diffs = [row[arm] for row in subset]
            scored = scores[arm][rule]["vs_dense_proxy"]
            if bridge.paired_p(diffs) != scored["p"] or sum(diffs) / n != scored["difference"]:
                raise ValueError("paired contrasts disagree with original scorer")
            comparisons[arm] = {
                "ties": diffs.count(0),
                "floor": bridge.paired_p([abs(x) for x in diffs]),
                "observed_p": scored["p"],
                "holm_reject": scored["holm_reject"],
            }
        result[rule] = {
            "n": n,
            "untied_floor": best,
            "any_rejection_possible": best <= FIRST_STEP,
            "comparisons": comparisons,
        }
    return result


def _unit_control(signs):
    """Inject mathematical hit pairs only. Use the lexical slot as a placeholder.
    Report the pooled comparison. All seven other contrasts are tied with dense.
    """
    pairs = {}
    for arm in sorted(bridge.ARMS):
        rows = []
        for i, sign in enumerate(signs):
            diff = sign if arm == "lexical" else 0
            rows.append(
                {
                    # Keep each adjacent +/- null pair in the same stratum.
                    "rule": RULES[(i // 2) % 2],
                    "real_hit": diff > 0,
                    "real_rank": 1 if diff > 0 else None,
                    "control_hit": diff < 0,
                    "control_rank": 1 if diff < 0 else None,
                }
            )
        pairs[arm] = rows
    scores = bridge._summarize(pairs)
    pooled = [scores[arm]["pooled"]["vs_dense_proxy"] for arm in FAMILY]
    return {
        "n": len(signs),
        "ties": signs.count(0),
        "family_rejections": sum(row["holm_reject"] for row in pooled),
        **scores["lexical"]["pooled"]["vs_dense_proxy"],
    }


def run_test_only() -> dict:
    return {
        "mode": "TEST_ONLY",
        "e2": "BLOCKED_E1_UNMET",
        "family_size": len(FAMILY),
        "alpha": ALPHA,
        "first_step": FIRST_STEP,
        "minimum_nonzero_pairs": next(
            n for n in count(1) if bridge.paired_p([1] * n) <= FIRST_STEP
        ),
        "resolution": _resolution(),
        "synthetic_math_only": {
            "positive": _unit_control([1] * 9 + [0]),
            "balanced_null": _unit_control([1, -1] * 5),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--test-only", action="store_true", required=True)
    parser.parse_args()
    print(json.dumps(run_test_only(), indent=2, allow_nan=False))
