# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""TEST_ONLY transition rehearsal for the Sep 10 rev 2.1 recognition question.

Run as scripts.experiments.recognition_bridge --test-only. No file or model
inputs. C1-a (2026-09-03, amendments 1–2) supplies the reporting contract.
E1 (2026-09-13 §§7–13) cannot be satisfied by any outcome of this rehearsal.
"""

import argparse
import hashlib
import json
import math
import random
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from core.learning import pre_planner_recognition, recognition
from core.learning.recognition import LeakageRefused
from scripts.experiments.recognition_fixtures import (
    DAY,
    WORDS,
    Case,
    Episode,
    Reference,
    Transition,
    fixtures,
)


def admit_pool(candidates, *, cutoff: str) -> list[recognition.Candidate]:
    """Check every row before any scoring. One execution root is one observation."""
    candidates = tuple(candidates)
    if any(type(c) is not recognition.Candidate or c.text != "" for c in candidates):
        raise LeakageRefused("candidate_prose")
    if any(not _root_ok(c.artifact_id) for c in candidates):
        raise LeakageRefused("invalid_root")
    for stamp in (cutoff, *(c.ts for c in candidates)):
        try:
            dt = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            raise recognition.LeakageRefused("invalid_timestamp") from None
        if dt.tzinfo != UTC or stamp != dt.isoformat(timespec="seconds"):
            raise recognition.LeakageRefused("noncanonical_timestamp")
    pool = recognition.eligible_candidates(candidates, cutoff=cutoff, strict=True)
    if tuple(pool) != candidates:
        raise LeakageRefused("incomplete_pool")
    if len({c.artifact_id for c in pool}) != len(pool):
        raise recognition.LeakageRefused("duplicate_root")
    return pool


def _root_ok(value) -> bool:
    return type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None


def _stamp(at: int) -> str:
    if type(at) is not int or not 0 <= at < 100 * DAY:
        raise LeakageRefused("invalid_timestamp")
    return (datetime(2099, 1, 1, tzinfo=UTC) + timedelta(seconds=at)).isoformat()


def _check_episode(ep: Episode, *, pending: bool, cutoff: int, seen: set[str]) -> None:
    if type(ep.word) is not int or ep.word not in range(len(WORDS)):
        raise LeakageRefused("surface")
    if type(ep.history) is not tuple or len(ep.history) != 2:
        raise LeakageRefused("history")
    for step in (*ep.history, ep.event):
        if type(step) is not Transition or step.source != "TEST_ONLY":
            raise LeakageRefused("source")
        _stamp(step.at)
        if not _root_ok(step.root) or step.root in seen:
            raise LeakageRefused("invalid_or_duplicate_root")
        seen.add(step.root)
        if any(
            type(v) is not int or v not in range(4) for v in (step.action, step.entity, step.state)
        ):
            raise LeakageRefused("feature")
        if pending and step is ep.event:
            if step.sensed is not None:
                raise LeakageRefused("target_in_cue")
        elif type(step.sensed) is not int or step.sensed not in range(4):
            raise LeakageRefused("unknown_target")
    if not ep.history[0].at < ep.history[1].at < ep.event.at:
        raise LeakageRefused("history_order")
    if type(ep.revisions) is not tuple:
        raise LeakageRefused("revision_order")
    last = ep.event.at
    for revision in ep.revisions:
        _stamp(revision)
        if revision >= cutoff or pending:
            raise LeakageRefused("future_revision")
        if revision <= last:
            raise LeakageRefused("revision_order")
        last = revision


def _check_inputs(prior, cue, control=None, *, seen: set[str]) -> None:
    # C1 L1/L2/L5. Use a common pool already available at BOTH cues.
    # No filtering or sampling before the actual strict C1 gate.
    if type(prior) is not tuple or any(
        type(ep) is not Episode or type(ep.event) is not Transition for ep in (*prior, cue)
    ):
        raise LeakageRefused("episode_schema")
    cutoff = cue.event.at
    if control is not None:
        if type(control) is not Episode or type(control.event) is not Transition:
            raise LeakageRefused("episode_schema")
        _stamp(cutoff)
        _stamp(control.event.at)
        if cue.event.at - control.event.at != DAY:
            raise LeakageRefused("control_time")
        cutoff = control.event.at
        _check_episode(control, pending=True, cutoff=cutoff, seen=seen)
    _check_episode(cue, pending=True, cutoff=cutoff, seen=seen)
    candidates = [recognition.Candidate(ep.event.root, _stamp(ep.event.at)) for ep in prior]
    admit_pool(candidates, cutoff=_stamp(cue.event.at))
    for ep in prior:
        if ep.event.at >= cutoff:
            raise LeakageRefused("control_cutoff")
        _check_episode(ep, pending=False, cutoff=cutoff, seen=seen)


def validate(cases: tuple[Case, ...]) -> None:
    """Stop the entire comparison before indexing even the first clean case."""
    seen = set()
    if type(cases) is not tuple:
        raise LeakageRefused("case_schema")
    for case in cases:
        if type(case) is not Case or type(case.label) is not Reference or case.control is None:
            raise LeakageRefused("case_schema")
        _check_inputs(case.prior, case.cue, case.control, seen=seen)
        cue, label = case.cue.event, case.label
        target = next((ep for ep in case.prior if ep.event.root == label.target), None)
        if target is None:
            raise LeakageRefused("missing_prior_target")
        if case.control.word == target.word:
            raise LeakageRefused("control_token")
        _stamp(label.at)
        if case.rule == "held_out_future":
            if label.at <= cue.at:
                raise LeakageRefused("label_time")
            if not _root_ok(label.root) or label.root in seen:
                raise LeakageRefused("label_source")
            seen.add(label.root)
            if case.cue.word == target.word:
                raise LeakageRefused("label_token")
        elif case.rule == "owner_back_reference":
            if (label.root, label.at) != (cue.root, cue.at) or case.cue.word != target.word:
                raise LeakageRefused("back_reference")
        else:
            raise LeakageRefused("unknown_rule")


@dataclass(frozen=True, slots=True)
class Features:
    """The entire situation input. No root, outcome, language or label."""

    entity: int
    action: int
    state: int
    clock: int
    previous: tuple[int, int]


def features(ep: Episode) -> Features:
    event = ep.event
    return Features(
        event.entity,
        event.action,
        event.state,
        event.at % DAY // 21600,
        (ep.history[0].action, ep.history[1].action),
    )


SEED = 20260903
KS = (1, 5, 20)
CONTRACTS = {
    "order@1": ("entity", "action", "clock", "previous_2", "previous_1"),
    "state@1": ("entity", "action", "clock", "state", "previous_1"),
}
ARMS = {"graph@1", "lexical", "dense_proxy"} | {
    name + suffix for name in CONTRACTS for suffix in ("", "/blind", "/shuffled")
}


def shuffle_time(rows: list[Features]) -> list[Features]:
    """Reassign prior time and predecessor bundles, preserving their joint histogram."""
    permuted = rows.copy()
    random.Random(SEED).shuffle(permuted)
    return [
        replace(x, clock=y.clock, previous=y.previous) for x, y in zip(rows, permuted, strict=True)
    ]


def _code(row: Features, contract: tuple[str, ...], *, blind: bool):
    # Role-bound sparse codes. Overlap is inverse Hamming distance at fixed width.
    values = {
        "entity": row.entity,
        "action": row.action,
        "state": row.state,
        "clock": row.clock,
        "previous_2": row.previous[0],
        "previous_1": row.previous[1],
    }
    return frozenset((role, values[role]) for role in contract if not (blind and role == "entity"))


def _spread(rows: list[Features], cue: Features) -> list[float]:
    """graph@1. Half of entity activation stays on adjacent roots. The rest
    spreads through their (state, action) nodes to all adjacent roots."""
    sizes = Counter((row.state, row.action) for row in rows)
    active = Counter((row.state, row.action) for row in rows if row.entity == cue.entity)
    if not active:
        return [0.0] * len(rows)
    return [
        ((row.entity == cue.entity) + active[row.state, row.action] / sizes[row.state, row.action])
        / (2 * active.total())
        for row in rows
    ]


def _dense_proxy(text: str) -> tuple[float, ...]:
    """Deterministic 64-D character trigram projection. No MiniLM or semantic claim."""
    trigrams = (text[i : i + 3].encode() for i in range(len(text) - 2))
    vectors = [hashlib.shake_256(gram).digest(64) for gram in trigrams]
    summed = [sum(v - 127.5 for v in column) for column in zip(*vectors, strict=True)]
    length = math.hypot(*summed)
    return tuple(x / length for x in summed)


def _rank(prior, scores) -> list[recognition.Nomination]:
    scored = sorted(zip(prior, scores, strict=True), key=lambda p: (-p[1], p[0].event.root))
    return [
        recognition.Nomination(ep.event.root, score, rank, bool(ep.revisions))
        for rank, (ep, score) in enumerate(scored[: KS[-1]], 1)
        if score > 0
    ]


def _language_controls(prior, cue):
    # Only these two comparators receive language. Both see the same closed
    # fixture captions. No caller-supplied prose and no model or receipt sink.
    text = f"What happened to the {WORDS[cue.word]}?"
    candidates = [
        pre_planner_recognition.PerceptCandidate(
            ep.event.root, _stamp(ep.event.at), f"I packed the {WORDS[ep.word]}."
        )
        for ep in prior
    ]
    receipt = pre_planner_recognition.nominate_at_percept(
        percept_text=text,
        percept_trace_id=cue.event.root,
        cutoff=_stamp(cue.event.at),
        candidates=candidates,
        enabled=True,
        sink_path=None,
        top_k=KS[-1],
        revised_ids={ep.event.root for ep in prior if ep.revisions},
        population_known=True,
    )
    if receipt["coverage"] != "complete" or receipt["operation"] != "ok":
        raise LeakageRefused("lexical_coverage")
    lexical = [recognition.Nomination(**n) for n in receipt["nominations"] if n["score"] > 0]
    vector = _dense_proxy(text)
    dense = _rank(prior, (math.sumprod(vector, _dense_proxy(c.text)) for c in candidates))
    return {"lexical": lexical, "dense_proxy": dense}


def nominate(prior: tuple[Episode, ...], cue: Episode | None) -> dict:
    """Nominate identities only. Never accept the reference as a search argument."""
    if cue is None or not prior:
        return {}
    _check_inputs(prior, cue, seen=set())
    rows = [features(ep) for ep in prior]
    query = features(cue)
    shuffled = shuffle_time(rows)
    result = _language_controls(prior, cue)
    result["graph@1"] = _rank(prior, _spread(rows, query))
    for name, contract in CONTRACTS.items():
        for suffix, pool in (("", rows), ("/blind", rows), ("/shuffled", shuffled)):
            blind = suffix == "/blind"
            key = _code(query, contract, blind=blind)
            scores = [len(key & _code(row, contract, blind=blind)) / len(key) for row in pool]
            result[name + suffix] = _rank(prior, scores)
    return result


def paired_p(differences: list[int]) -> float:
    """Exact two-sided sign flips of paired Δ differences, including both tails' ties."""
    counts = Counter({0: 1})
    for diff in differences:
        next_counts = Counter()
        for total, count in counts.items():
            next_counts[total + diff] += count
            next_counts[total - diff] += count
        counts = next_counts
    threshold = abs(sum(differences))
    return sum(n for total, n in counts.items() if abs(total) >= threshold) / counts.total()


def _rank_of(nominations, target: str) -> int | None:
    return next((n.rank for n in nominations if n.artifact_id == target), None)


def _summarize(pairs: dict) -> dict:
    """C1-a Amendment 2. Keep pairs aligned within each rule and compare to the proxy."""
    report = {}
    for arm, rows in pairs.items():
        report[arm] = recognition.stratified_report(rows)
        for k in KS:
            at_k = recognition.stratified_report(
                [
                    {
                        "rule": r["rule"],
                        "real_hit": r["real_hit"] and r["real_rank"] <= k,
                        "control_hit": r["control_hit"] and r["control_rank"] <= k,
                    }
                    for r in rows
                ]
            )
            for rule, subset in at_k.items():
                # Exactly one reference per fixture. Short lists leave empty
                # slots at the requested depth, including when an arm abstains.
                row = report[arm][rule]
                row[f"precision@{k}"] = subset["real_hit_rate"] / k
                row[f"recall@{k}"] = subset["real_hit_rate"]
                if k != KS[-1]:
                    row[f"hit@{k}"] = subset["real_hit_rate"]
                    row[f"control@{k}"] = subset["control_hit_rate"]

    for rule in report["dense_proxy"]:
        deltas = {
            arm: [
                r["real_hit"] - r["control_hit"]
                for r in rows
                if rule == "pooled" or r["rule"] == rule
            ]
            for arm, rows in pairs.items()
        }
        pvalues = {}
        for arm, diffs in deltas.items():
            summary = report[arm][rule]
            summary["ci95"] = recognition.paired_bootstrap_ci(diffs, resamples=10000, seed=SEED)
            if arm == "dense_proxy":
                continue
            paired = [x - y for x, y in zip(diffs, deltas["dense_proxy"], strict=True)]
            pvalues[arm] = paired_p(paired)
            summary["vs_dense_proxy"] = {
                "difference": sum(paired) / len(paired),
                "ci95": recognition.paired_bootstrap_ci(paired, resamples=10000, seed=SEED),
                "p": pvalues[arm],
            }
        for arm, reject in recognition.holm_bonferroni(pvalues, alpha=0.05).items():
            report[arm][rule]["vs_dense_proxy"]["holm_reject"] = reject
        for name in CONTRACTS:
            report[name][rule]["shuffle_at_least_as_large"] = (
                report[name + "/shuffled"][rule]["delta"] >= report[name][rule]["delta"]
            )
    return report


def evaluate(cases: tuple[Case, ...]) -> dict:
    validate(cases)
    if {c.rule for c in cases} != {"owner_back_reference", "held_out_future"}:
        raise LeakageRefused("missing_stratum")
    pairs = {}
    for case in cases:
        real = nominate(case.prior, case.cue)
        control = nominate(case.prior, case.control)
        if real.keys() != ARMS or control.keys() != ARMS:
            raise LeakageRefused("incomplete_pair")
        for arm in real:
            r = _rank_of(real[arm], case.label.target)
            c = _rank_of(control[arm], case.label.target)
            pairs.setdefault(arm, []).append(
                {
                    "rule": case.rule,
                    "real_rank": r,
                    "control_rank": c,
                    "real_hit": r is not None,
                    "control_hit": c is not None,
                }
            )
    return _summarize(pairs)


def run_test_only() -> dict:
    """No E1 success receipt exists here. A toy run cannot advance that gate."""
    cases = fixtures()
    return {
        "mode": "TEST_ONLY",
        "fixture": "crossed_contexts@2",
        "e1_census_2026_09_13": "NOT_READY",
        "e1_prospective_win": "UNVERIFIED",
        "e2": "BLOCKED_E1_UNMET",
        "frozen_c1a": {
            "status": "UNEXECUTED",
            "sha256": "073f72253aff14acbad428fc1f1f8b1340628d155337d3b6587f3ab7e795c108",
            "owner_back_reference": 39,
            "held_out_future": 39,
        },
        "real_transitions": "UNEXECUTED",
        "primary_k": KS[-1],
        "pool_sizes": [len(case.prior) for case in cases],
        "seed": SEED,
        "contracts": dict(CONTRACTS),
        "dense": "TEST_ONLY_CHAR_TRIGRAM_PROXY",
        "synthetic": evaluate(cases),
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--test-only",
        action="store_true",
        required=True,
        help="run built-in synthetic controls only. E2 blocked on E1.",
    )
    parser.parse_args(argv)
    print(json.dumps(run_test_only(), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
