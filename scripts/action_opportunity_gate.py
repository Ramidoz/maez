#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""ACTIVATION READINESS GATE for the semantic action-opportunity faculty.

Deliberately NOT a unit test. Unit tests answer "is the code correct";
this answers "has the classifier earned the right to route production
traffic". Keeping them apart is the point: if the activation target lived
in the test suite, a red suite would pressure someone into tuning the
number instead of earning it, and a green suite would read as permission.

    tests green  !=  classifier approved for activation

Exit 0 = gate PASS. Exit 1 = gate FAIL. Both print the full table.

Run:  LD_LIBRARY_PATH=vendor/sqlite/lib .venv/bin/python scripts/action_opportunity_gate.py
"""

from __future__ import annotations

import sys

#: Owner-set activation criterion. NOT to be relaxed to match a measurement.
FP_RATE_TARGET = 0.05


def main() -> int:
    import core.brain.brain_loop as bl
    from core.dispatcher.action_opportunity import SEMANTIC_MARGIN, classify
    from tests.fixtures.action_opportunity_corpus import CORPUS

    def combined(text: str) -> bool:
        return (
            bl._action_intent_syntactic_floor(text, referents=()) == "explicit_request"
            or classify(text).is_opportunity
        )

    tp = tn = fp = fn = 0
    errors = []
    for text, label, family in CORPUS:
        got = 1 if combined(text) else 0
        if got and label:
            tp += 1
        elif not got and not label:
            tn += 1
        elif got and not label:
            fp += 1
            errors.append(("FP", family, text))
        else:
            fn += 1
            errors.append(("FN", family, text))

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    fp_rate = fp / (fp + tn) if fp + tn else 0.0
    passed = fp_rate <= FP_RATE_TARGET

    print("ACTION-OPPORTUNITY ACTIVATION READINESS")
    print(f"  corpus            : {len(CORPUS)} cases (frozen)")
    print(f"  threshold         : {SEMANTIC_MARGIN}")
    print(f"  TP/TN/FP/FN       : {tp}/{tn}/{fp}/{fn}")
    print(f"  precision         : {precision:.1%}")
    print(f"  recall            : {recall:.1%}")
    print(f"  FP rate on convo  : {fp}/{fp + tn} = {fp_rate:.1%}  (target <= {FP_RATE_TARGET:.0%})")
    print()
    print(f"  ACTIVATION QUALITY GATE: {'PASS' if passed else 'FAIL'}")
    if not passed:
        print("  -> activation is FORBIDDEN while this gate is red.")
    print()
    print("  every error:")
    for kind, family, text in errors:
        print(f"    {kind} [{family}] {text}")
    print()
    print("  KNOWN, deliberately unfixed:")
    print("    SEMANTIC_V1_KNOWN_FP - non-action imperative / abstention idiom")
    print("      'Nah, leave the service alone.' — the parser now correctly")
    print("      exposes 'leave the service alone' to the encoder, which reads")
    print("      it as action-like and misses that it means do nothing.")
    print("      NOT patched: no idiom regex, no archetype, no threshold move.")
    print("      Live shadow decides whether this is a laboratory edge or a")
    print("      real family (leave it alone / don't bother / no need to check).")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
