"""Offline E1 evidence audit, frozen 2026-09-13. No live defaults or qualification.

Use --history for each copied spine JSONL sink. An optional TEST_ONLY journal
binds an ordered, serial prediction -> native receipt -> score -> count delta
stream to that exact history. Stage-1 frames and Step-2 scores do not encode
these contracts. No historical prediction is reconstructed or scored.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from core.actions import witness
from scripts.experiments import e1_baselines as baselines
from scripts.experiments import e1_evidence as evidence

VERSION = "e1.count_table@1"
PREDICTION = "e1.prediction@1"
SCORE = "e1.score@1"
DELTA = "e1.count_delta@1"


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _hash(obj):
    return hashlib.sha256(_encode(obj)).hexdigest()


def freeze(history, training, at):
    """Bind an explicit implementation, inputs and stopping rule before the first act."""
    files = (__file__, evidence.__file__, baselines.__file__, witness.__file__)
    roots = sorted(t.root for t in training)
    return {
        "schema_version": "e1.freeze@1",
        "scope": "TEST_ONLY",
        "recorded_at": at,
        "predictor_version": VERSION,
        "calendar": evidence.ZONE.key,
        "roots": roots,
        "root_sha256": _hash(roots),
        "history_sha256": _hash(history),
        "implementation_sha256": _hash(
            [hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files]
        ),
        "baselines": list(baselines.BASELINES),
        "metrics": [*baselines.METRICS, "ece10"],
        "required_future": 100,
        "calendar_days": 60,
    }


def prediction(
    table, *, root, action, tier, fingerprint, path, pre_sha256, available, emitted, recorded
):
    """Only pre-action inputs are admitted to the predictor."""
    target = evidence.target_class(path)
    return {
        "schema_version": PREDICTION,
        "execution_root_id": root,
        "predictor_version": VERSION,
        "available_at": available,
        "emitted_at": emitted,
        "recorded_at": recorded,
        "tier": tier,
        "authority_decision": "permitted",
        "execution_fingerprint": fingerprint,
        "target_path_sha256": _hash(path) if path else None,
        "pre_sha256": pre_sha256,
        "situation": [action, target, table.last.get(action)],
        "probabilities": table.predict(action, target),
    }


def score(pred, row, t, at):
    return {
        "schema_version": SCORE,
        "execution_root_id": t.root,
        "recorded_at": at,
        "receipt_sha256": _hash(row),
        "prediction_sha256": _hash(pred),
        "outcome": t.outcome,
        "losses": baselines.losses(pred["probabilities"], t.outcome),
    }


def delta(pred, scored, at):
    return {
        "schema_version": DELTA,
        "execution_root_id": pred["execution_root_id"],
        "recorded_at": at,
        "score_sha256": _hash(scored),
        "situation": pred["situation"],
        "outcome": scored["outcome"],
        "increment": 1,
    }


def _check_chain(table, previous, as_of, t, pred, row, scored, update):
    if not pred:
        return "missing_prediction"
    available, emitted, recorded = (
        pred.get(k) for k in ("available_at", "emitted_at", "recorded_at")
    )
    if not all(map(evidence.instant, (available, emitted, recorded))):
        return "unknown_field"
    if recorded >= t.start:
        return "retrospective_prediction"
    if not previous < available < emitted < recorded or t.end > as_of:
        return "invalid_order"
    state = row.get("state_transition") or {}
    expected = prediction(
        table,
        root=t.root,
        action=t.action,
        tier=row["tier"],
        fingerprint=row.get("execution_fingerprint"),
        path=state.get("target_path"),
        pre_sha256=state.get("pre_sha256"),
        available=available,
        emitted=emitted,
        recorded=recorded,
    )
    if expected["probabilities"] is None or not (
        isinstance(expected["execution_fingerprint"], str)
        and evidence.SPINE_ID.fullmatch(expected["execution_fingerprint"])
    ):
        return "unknown_field"
    # Compare to a refold, but always score the durable bytes, never a replacement.
    if _encode(pred) != _encode(expected):
        return "prediction_mismatch"
    s, u = scored.get("recorded_at"), update.get("recorded_at")
    if (
        not evidence.instant(s)
        or not t.end < s <= as_of
        or _encode(scored) != _encode(score(pred, row, t, s))
    ):
        return "invalid_score"
    if (
        not evidence.instant(u)
        or not s < u <= as_of
        or _encode(update) != _encode(delta(pred, scored, u))
    ):
        return "invalid_delta"
    return None


def _groups(events):
    """Preserve physical append order. Never sort a late prediction into place."""
    i = 0
    while i < len(events):

        def take(schema):
            nonlocal i
            if i < len(events) and events[i].get("schema_version") == schema:
                i += 1
                return events[i - 1]
            return {}

        pred = take(PREDICTION)
        if i == len(events) or events[i].get("schema_version") not in evidence.RECEIPTS:
            raise ValueError("invalid_journal_order")
        row = events[i]
        i += 1
        yield pred, row, take(SCORE), take(DELTA)


def _holdout_failures(n, families):
    failed = []
    if n < 100:
        failed.append("min_100_scored")
    if sum(count >= 20 for count in families.values()) < 3:
        failed.append("min_3_families_ge20")
    return failed


def _prospective(history, training, journal, as_of):
    report = {
        "status": "NOT_STARTED",
        "eligible_scored": 0,
        "exclusions": {},
        "failed": _holdout_failures(0, {}),
    }
    if not journal:
        return report
    frozen, events = journal[0], journal[1:]
    at = frozen.get("recorded_at")
    if (
        not evidence.instant(at)
        or not evidence.instant(as_of)
        or at > as_of
        or any(t.end >= at for t in training)
        or _encode(frozen) != _encode(freeze(history, training, at))
    ):
        raise ValueError("invalid_freeze")
    deadline = (datetime.fromtimestamp(at, evidence.ZONE) + timedelta(days=60)).timestamp()
    historical = evidence.roots(history)
    training_roots = set(frozen["roots"])
    counts = historical.copy()
    table = baselines.CountTable(training)
    errors, families = Counter(), Counter()
    observations = {}
    previous = at
    stopped = invalid = False
    examined = completed = missing = 0
    for pred, row, scored, update in _groups(events):
        examined += 1
        candidate = witness.is_ordinary_life(row) and row.get("execution_completed") is True
        completed += candidate
        # Even an excluded receipt can close the window. No later append can
        # retroactively add a score once the journal has crossed the deadline.
        stamps = (
            pred.get("recorded_at"),
            row.get("started_at"),
            row.get("ended_at"),
            scored.get("recorded_at"),
        )
        latest = max((v for v in stamps if evidence.instant(v)), default=previous)
        if latest > deadline and as_of >= deadline:
            errors["past_deadline"] += 1
            break
        root = row.get("execution_root_id")
        if evidence.known(root):
            counts[root] += 1
            if root in training_roots:
                invalid = True  # a frozen training example has been reused
            if counts[root] == 2 and root not in historical:
                errors["duplicate_root"] += 1  # the earlier copy, too
                if root in observations:
                    earlier, _ = observations.pop(root)
                    families[earlier.action] -= 1
                    invalid = True  # any later update depended on an ineligible score
        t, reasons = evidence.inspect_receipt(row, counts)
        if t and invalid:
            reasons.add("unverified_prefix")
        elif t:
            reason = _check_chain(table, previous, as_of, t, pred, row, scored, update)
            if reason:
                reasons.add(reason)
        if candidate:
            missing += bool(reasons & {"unknown_field", "no_witness_class"})
        if reasons:
            errors.update(reasons)
            # A missing forecast for a witnessed event leaves the next
            # same-family prior unverified, even if no delta was written.
            previous = max(previous, latest)
            if t or scored or update:
                invalid = True
            continue
        observations[t.root] = t, pred["probabilities"]
        families[t.action] += 1
        table.update(t)
        previous = update["recorded_at"]
        if not _holdout_failures(len(observations), families):
            stopped = True
            break  # later appends cannot alter the first stopping population

    report.update(
        receipts=examined,
        ordinary_completed=completed,
        missing=missing,
        after_stop=sum(e.get("schema_version") in evidence.RECEIPTS for e in events) - examined,
        eligible_scored=len(observations),
        failed=_holdout_failures(len(observations), families),
        families=dict(families),
        exclusions=dict(errors),
        excluded=examined - len(observations),
        deadline=deadline,
    )
    if invalid:
        report["status"] = "INVALID"
    elif stopped:
        report["status"] = "STOPPED"
        report["metrics"] = baselines.evaluate(training, list(observations.values()))
    else:
        report["status"] = "NOT_CONCLUDED" if as_of >= deadline else "COLLECTING"
    return report


def audit(history, journal=(), *, as_of=None):
    """Read-only. An eligible fixture can exercise gates but never confer standing."""
    history = list(history)
    report, training = evidence.census(history)
    try:
        if journal and report["readiness"] != "READY":
            raise ValueError("history_not_ready")
        prospective = _prospective(history, training, journal, as_of)
    except (ValueError, OverflowError) as exc:
        reason = (
            str(exc)
            if str(exc) in {"invalid_journal_order", "history_not_ready", "invalid_freeze"}
            else "invalid_record"
        )
        prospective = {"status": "INVALID", "eligible_scored": 0, "exclusions": {reason: 1}}
    return {
        "evidence_class": "TEST_ONLY"
        if journal or any(map(evidence.is_fixture, history))
        else "OFFLINE_UNVERIFIED",
        "real_qualification": "UNEXECUTED",
        "historical_training": report,
        "prospective": prospective,
    }


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        rows = [json.loads(line, object_pairs_hook=_unique_fields) for line in stream]
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("invalid_record")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--test-only", action="store_true", help="run a disposable cold-read rehearsal"
    )
    src.add_argument(
        "--history", action="append", type=Path, help="copied receipt JSONL (repeat per sink)"
    )
    parser.add_argument("--journal", type=Path, help="TEST_ONLY append-only forecast journal")
    parser.add_argument("--as-of", type=float, help="explicit audit cutoff, epoch seconds")
    args = parser.parse_args()
    if (args.journal is None) != (args.as_of is None) or (args.test_only and args.journal):
        parser.error("--journal and --as-of require each other and --history")
    try:
        if args.test_only:
            from scripts.experiments.e1_test_only import make_fixture

            with tempfile.TemporaryDirectory(prefix="e1_test_only_") as tmp:
                h, j, now = make_fixture(Path(tmp))
                report = audit(read_jsonl(h), read_jsonl(j), as_of=now)
        else:
            history = [row for path in args.history for row in read_jsonl(path)]
            report = audit(
                history, read_jsonl(args.journal) if args.journal else (), as_of=args.as_of
            )
    except (ValueError, OSError, OverflowError):
        parser.error("invalid or unreadable evidence")
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
