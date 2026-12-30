"""F1 on an isolated copy. Run with python -m scripts.memory_retrospective_miss_census.

Recorded final renderers take precedence. In their absence, the top K of a
deterministic lexical replay model delivery, never historical use. The denominator
counts witnessed outcomes with at least one independent anticipating occurrence.
A trim is a delivery miss. The default report contains aggregates only.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import sys

from core.learning.evidence_ancestry import RESOLUTION_RECEIPT
from core.learning.recognition import Candidate, eligible_candidates
from core.memory.lived_recall import _stem, _STOPWORDS, _TOKEN_RE, _tokenize
from core.plastic.memory_experiment_reader import (
    MemoryExperimentReader,
    UnavailableSource,
    _isolated_path,
    _strings,
    objects,
    utc,
)
from core.routing.prompt_delivery_receipt import DISPOSITION_USED

CATEGORIES = (
    "reached_and_delivered",
    "reached_but_trimmed",
    "missed_but_present_in_layer0",
    "no_prior_record_in_layer0",
    "unavailable_prefix",
)


def _terms(text):
    # Do not count a stem and its prefix bridge as two independent matches.
    return {
        _stem(t)
        for t in _TOKEN_RE.findall((text or "").lower())
        if len(t) > 2 and t not in _STOPWORDS and not t.isnumeric()
    }


def _linked(record, outcome, terms):
    if record.source_id == outcome.target_ref:
        return True
    for key in ("target_ref", "claim_id", "skill_name", "entity"):
        value = getattr(outcome, key)
        if value and value == getattr(record, key):
            return True
    return len(terms & _terms(record.text)) >= 2


def lexical_baseline(records, cue):
    """Rank by lived-recall token overlap. Never query using a verdict or target ID."""
    query = set(_tokenize(cue))
    scored = []
    if query:
        for row in records:
            words = set(_tokenize(" ".join([row.text or "", row.entity, row.skill_name])))
            overlap = len(words & query)
            if overlap:
                scored.append((-overlap / len(words | query), row.source_id))
    return [key for _, key in sorted(scored)]


def _from_trace(row):
    used = [
        p
        for p in row.get("prompt_delivery_receipts", ())
        if p["disposition"] == DISPOSITION_USED and p["attempted"] is True
    ]
    if len(used) > 1:
        raise ValueError("ambiguous final renderer")
    statuses = {}
    if used:
        for item in used[0]["items"]:
            if item["source_type"] not in {"memory_context", "memory_evidence", "dialogue_anchor"}:
                continue
            key = item.get("canonical_id")
            if (
                not key
                and item.get("id_basis") == "durable_id"
                and item["source_type"] != "dialogue_anchor"
            ):
                key = item["item_id"]
            if key and type(item["delivered"]) is bool:
                statuses[key] = statuses.get(key, False) or item["delivered"]
    for item in row.get("evidence_ancestry", {}).get("exposures", ()):
        if item.get("resolution") != RESOLUTION_RECEIPT or type(item.get("delivered")) is not bool:
            continue
        if used and item["surface"] != "lived_recall":
            continue  # legacy Chroma render precedes focused budgeting
        key = item["evidence_id"]
        statuses[key] = statuses.get(key, False) or item["delivered"]
    return statuses


def _receipts(reader):
    """Join only exact outcome, execution root or trace identities."""
    by_id = defaultdict(list)
    explicit = reader.log("prompt_delivery_receipts.jsonl")
    traces = reader.log("traces")
    files = []
    if traces.is_dir():
        files = [reader.log(p) for p in sorted(traces.glob("*.jsonl"))]
    if explicit.exists():
        files.append(explicit)
    for path in files:
        for row in objects(path):
            if not reader._allowed({"bond_scope": "owner", **row}):
                continue
            if path == explicit:
                keys = _strings([row["outcome_id"]])
                at = utc(row["at"])
                statuses = dict.fromkeys(_strings(row["delivered_ids"]), True)
                trimmed = _strings(row["trimmed_ids"])
                if statuses.keys() & set(trimmed):
                    raise ValueError("conflicting delivery")
                statuses.update(dict.fromkeys(trimmed, False))
            else:
                statuses = _from_trace(row)
                if not statuses:
                    continue
                # Turn entry precedes the tool calls. It cannot date a final
                # prompt. Reply finalization is a conservative upper bound.
                end = row.get("source_finalized_at") or row.get("evidence_ancestry", {}).get(
                    "source_finalized_at"
                )
                if not end:
                    continue
                at = utc(end)
                if at < utc(row["created_at"]):
                    raise ValueError("inverted trace clocks")
                keys = _strings([row["trace_id"], *row.get("execution_root_ids", ())])
            for key in keys:
                by_id[key].append((at, statuses))
    return by_id


def _delivery(records, outcome, receipts, baseline, k):
    if receipts is None:
        raise ValueError("unverifiable delivery journal")
    instant = utc(outcome.occurred_at_utc)
    keys = {outcome.outcome_id, outcome.trace_id, *outcome.root_ancestry}
    joins = {
        id(status): (at, status)
        for key in keys
        for at, status in receipts.get(key, ())
        if at < instant
    }
    if len(joins) > 1:
        raise ValueError("ambiguous trace join")
    if joins:
        at, status = next(iter(joins.values()))
        if any(
            max(r.occurred_at_utc, r.acquired_at_utc) > at and r.source_id in status
            for r in records
        ):
            raise ValueError("receipt predates memory")
        delivered = [key for key, seen in status.items() if seen]
        return set(delivered[:k]), set(status), "recorded"
    cue = outcome.cue or outcome.skill_name or outcome.entity
    if baseline is lexical_baseline and not _tokenize(cue):
        raise ValueError("no query for lexical replay")
    ranked = list(dict.fromkeys(baseline(records, cue)))
    return set(ranked[:k]), set(ranked), "replayed"


def _classify(reader, outcome, receipts, baseline, k):
    at = utc(outcome.occurred_at_utc)
    cutoff = datetime.fromisoformat(at) - timedelta(microseconds=1)
    prefix, unavailable, high_water = reader.prefix(knowledge_cutoff_utc=cutoff)
    roots = set(outcome.root_ancestry)
    if not roots:
        return "unavailable_prefix", None
    records = [r for r in prefix if roots.isdisjoint(r.root_ancestry)]
    eligible_candidates(
        (Candidate(r.source_id, max(r.occurred_at_utc, r.acquired_at_utc)) for r in records),
        cutoff=at,
    )
    terms = _terms(outcome.cue)
    linked = {r.source_id for r in records if _linked(r, outcome, terms)}
    if not linked:
        issues = {s.source_name: s.reason for s in unavailable}
        if (
            "layer0" in issues
            or issues.get("layer0.jsonl") == "invalid_export"
            or issues.get("ledger.db") not in (None, "absent")
            or (not prefix and high_water is None and "layer0.jsonl" in issues)
        ):
            return "unavailable_prefix", None
        return "no_prior_record_in_layer0", None
    try:
        delivered, reached, mode = _delivery(records, outcome, receipts, baseline, k)
    except ValueError:
        return "unavailable_prefix", None
    if linked & delivered:
        return "reached_and_delivered", mode
    if linked & reached:
        return "reached_but_trimmed", mode
    if (
        mode == "replayed"
        and baseline is lexical_baseline
        and any(r.source_id in linked and not (r.text or r.skill_name or r.entity) for r in records)
    ):
        return "unavailable_prefix", None
    return "missed_but_present_in_layer0", mode


def census(reader, *, min_evaluable=10, k=6, baseline=lexical_baseline, outcomes=None):
    if min_evaluable < 1 or k < 1:
        raise ValueError("positive budgets required")
    snapshot = reader.read(knowledge_cutoff_utc=datetime.max.replace(tzinfo=timezone.utc))
    counts = dict.fromkeys(CATEGORIES, 0)
    modes = {"recorded": 0, "replayed": 0}
    unavailable = list(snapshot.unavailable_sources)
    try:
        receipts = _receipts(reader)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        receipts = None
        unavailable.append(UnavailableSource("prompt_delivery_receipts", "verification_failed"))
    for outcome in sorted(
        snapshot.witnessed_outcomes if outcomes is None else outcomes,
        key=lambda o: o.occurred_at_utc,
    ):
        category, mode = _classify(reader, outcome, receipts, baseline, k)
        counts[category] += 1
        if mode:
            modes[mode] += 1
    n = sum(modes.values())
    misses = n - counts["reached_and_delivered"]
    verdict = (
        "INSUFFICIENT_EVIDENCE"
        if n < min_evaluable
        else ("PREMATURE_ZERO_DEMAND" if misses * 20 < n else "DEMAND_CONFIRMED")
    )
    return dict(
        verdict=verdict,
        counts=counts,
        evaluable=n,
        miss_rate=misses / n if n else None,
        min_evaluable=min_evaluable,
        k=k,
        delivery_basis=modes,
        lifecycle_stage=reader.lifecycle_stage,
        attributed_excluded=snapshot.attributed_excluded,
        unavailable_sources=[dict(source=s.source_name, reason=s.reason) for s in unavailable],
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-dir", required=True)
    parser.add_argument("--json-out")
    parser.add_argument("--min-evaluable", type=int, default=10)
    parser.add_argument("--k", type=int, default=6)
    parser.add_argument(
        "--lifecycle-stage", choices=("gestation", "lived", "rehearsal"), default="gestation"
    )
    args = parser.parse_args(argv)
    try:
        reader = MemoryExperimentReader(args.snapshot_dir, lifecycle_stage=args.lifecycle_stage)
        if args.json_out:
            out = _isolated_path(args.json_out)
            if out.is_relative_to(reader.root):
                raise ValueError("write reports outside the snapshot")
        summary = json.dumps(
            census(reader, min_evaluable=args.min_evaluable, k=args.k), sort_keys=True, indent=2
        )
        if args.json_out:
            with out.open("x", encoding="utf8") as stream:
                stream.write(summary + "\n")
        else:
            print(summary)
        return 0
    except (ValueError, OSError, TypeError, KeyError, OverflowError, AttributeError):
        print(
            "F1 refused. Use an isolated snapshot outside live memory/ and logs/, valid receipts, positive budgets and a new output file outside the snapshot.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
