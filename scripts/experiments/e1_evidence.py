"""Frozen E1 §§2,4,5,7. Read the original spine receipts, never reconstructed atoms.

The first observation can train family frequencies (as in Census 1). It has
no S1 cell until an earlier same-family consequence is actually known.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

from core.actions import witness

ZONE = ZoneInfo("America/Chicago")  # Decision 29 / ADR 0034, explicit offline calendar
SPINE_ID = re.compile("[0-9a-f]{32}")
SHA256 = re.compile("[0-9a-f]{64}")
RECEIPTS = ("execution-receipt-v1", "telegram-egress-sent-v1")
CLASSES = ("WITNESSED_CHANGE", "WITNESSED_NO_CHANGE", "CHANNEL_SUCCESS", "CHANNEL_FAILURE")


@dataclass(frozen=True)
class Transition:
    root: str
    action: str
    target: str
    outcome: str
    start: float
    end: float


def instant(value) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and bool(datetime.fromtimestamp(value, ZONE))
    except (OSError, OverflowError, ValueError):
        return False


def known(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip().lower() != "unknown"


def digest(value) -> bool:
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def target_class(path: str | None) -> str:
    return (PurePosixPath(path).suffix if path else "") or "none"


def is_fixture(row):
    tags = row.get("corroboration")
    return isinstance(tags, dict) and tags.get("e1_fixture") == "TEST_ONLY"


def roots(rows):
    return Counter(r["execution_root_id"] for r in rows if known(r.get("execution_root_id")))


def _source_checks(row, reasons):
    # Not stated is unknown, by the owner's order of 26 December 2026. §2.1 has this
    # rule for required fields, but §2 doesn't list these two.
    origin, join = row.get("origin"), row.get("join_class")
    if origin in ("user_utterance", "external_web", "testimony"):
        reasons.add("testimony_target")
    elif origin in ("formation_hypothesis", "formation"):
        reasons.add("formation_hypothesis")
    elif origin in ("brain_inference", "inferred"):
        reasons.add("inferred_target")
    elif origin != "sensor":
        reasons.add("unknown_field")
    if not known(join):
        reasons.add("unknown_field")
    elif join != "witnessed":
        reasons.add("no_witness_class")
    # §12: no bus admission or wall-to-monotonic bridge. Negative coverage
    # disqualifies. A required channel cannot be proven by an unbound flag.
    coverage = row.get("channel_coverage")
    if isinstance(coverage, dict) and (coverage.get("gaps_intersecting") or coverage.get("losses")):
        reasons.add("channel_gap")
    standing = coverage.get("standing") if isinstance(coverage, dict) else coverage
    if standing in ("gap", "gapped", "unavailable", "instants_only_gapped"):
        reasons.add("channel_gap")
    elif row.get("required_channels") or ("channel_coverage" in row and standing != "covering"):
        reasons.add("unknown_field")


def inspect_receipt(row, counts) -> tuple[Transition | None, set[str]]:
    """All applicable reasons. Count a row only once in any union denominator."""
    reasons = set()
    root, action = row.get("execution_root_id"), row.get("action")
    start, end = row.get("started_at"), row.get("ended_at")
    auth, status = row.get("authority_decision"), row.get("result_status")
    if not witness.is_ordinary_life(row):
        reasons.add("not_ordinary_life")
    if known(root) and counts[root] > 1:
        reasons.add("duplicate_root")
    if (
        not all(known(v) for v in (root, action, auth))
        or not SPINE_ID.fullmatch(root)
        or type(row.get("tier")) is not int
    ):
        reasons.add("unknown_field")
    if row.get("schema_version") not in RECEIPTS or not instant(start) or not instant(end):
        reasons.add("unknown_field")
    elif end < start:
        reasons.add("invalid_interval")
    for key in ("execution_started", "execution_completed"):
        if type(row.get(key)) is not bool:
            reasons.add("unknown_field")
        if row.get(key) is not True:
            reasons.add("not_completed")
    if auth in ("refused", "pending") or status in (
        "pending",
        "authority_refused",
        "duplicate_suppressed",
        "cancelled",
        "skipped",
    ):
        reasons.add("not_completed")
    elif auth != "permitted":
        reasons.add("unknown_field")
    _source_checks(row, reasons)
    wc = witness.witness_class(acted=row, sensed=row)
    if row.get("execution_completed") is True and wc not in ("WC1", "WC3"):
        reasons.add("no_witness_class")
    state = row.get("state_transition")
    path = None
    if state is not None:
        # Never fall through to WC1 on a partial state target.
        if (
            wc != "WC3"
            or not isinstance(state, dict)
            or not known(state.get("target_path"))
            or not digest(state.get("pre_sha256"))
            or not digest(state.get("post_sha256"))
        ):
            reasons.add("unknown_field")
        else:
            path = state["target_path"]
            outcome = CLASSES[0] if state["pre_sha256"] != state["post_sha256"] else CLASSES[1]
    elif wc == "WC1":
        rc, output, transport = (
            row.get("returncode"),
            row.get("output_sha256"),
            row.get("transport_return"),
        )
        if (
            (rc is not None and type(rc) is not int)
            or (output is not None and not digest(output))
            or (
                transport is not None
                and (not isinstance(transport, dict) or not known(transport.get("message_id")))
            )
            or (
                rc != 0
                and status
                not in (
                    "success",
                    "sent",
                    "ok",
                    "runtime_error",
                    "input_error",
                    "transport_error",
                    "error",
                    "failure",
                    "failed",
                    "timeout",
                )
            )
        ):
            reasons.add("unknown_field")
        outcome = CLASSES[2] if rc == 0 or status in ("success", "sent", "ok") else CLASSES[3]
    if reasons:
        return None, reasons
    if not witness.executed_transitions([row]):
        return None, {"no_witness_class"}
    return Transition(root, action, target_class(path), outcome, start, end), set()


def situations(transitions):
    """Pre-action features only, even for overlapping or out-of-order receipts."""
    completed = defaultdict(list)
    for t in transitions:  # sorted by completion, then root
        times = completed[t.action]
        i = bisect_left(times, (t.start,))
        previous = times[i - 1][1] if i and (i == 1 or times[i - 2][0] != times[i - 1][0]) else None
        yield t, previous
        times.append((t.end, t.outcome))


def census(rows):
    counts = roots(rows)
    reasons, provenance, standings = Counter(), Counter(), Counter()
    eligible = []
    denominator = missing = 0
    for row in rows:
        cls = row.get("provenance_class")
        provenance[cls if known(cls) else "unknown"] += 1
        t, errors = inspect_receipt(row, counts)
        if any(key in row for key in ("prediction_opportunity", "prediction", "predictions")):
            errors.add("prediction_in_history")
            t = None
        reasons.update(errors)
        if witness.is_ordinary_life(row) and row.get("execution_completed") is True:
            denominator += 1
            missing += bool(errors & {"unknown_field", "no_witness_class"})
        if t:
            eligible.append(t)
            standings[witness.witness_class(acted=row, sensed=row)] += 1
        elif "not_ordinary_life" in errors:
            standings["not_ordinary_life"] += 1
        elif "not_completed" in errors:
            standings["attempt_only"] += 1
        else:
            standings["disqualified"] += 1

    eligible.sort(key=lambda t: (t.end, t.root))
    cells = Counter((t.action, t.target, prior) for t, prior in situations(eligible) if prior)
    repeated = sum(n >= 5 for n in cells.values())
    n = len(eligible)
    days = len({datetime.fromtimestamp(t.start, ZONE).date() for t in eligible})
    families = Counter(t.action for t in eligible)
    outcomes = Counter(t.outcome for t in eligible)
    by_action = defaultdict(Counter)
    for t in eligible:
        by_action[t.action][t.outcome] += 1
    minority = {a: families[a] - max(hist.values()) for a, hist in by_action.items()}
    majority = max(outcomes.values(), default=0)
    checks = {
        "min_200_eligible": n >= 200,
        "min_3_families_ge30": sum(v >= 30 for v in families.values()) >= 3,
        "majority_le_85pct": bool(n) and 100 * majority <= 85 * n,
        "ge2_families_minority_ge10pct": sum(10 * v >= families[a] for a, v in minority.items())
        >= 2,
        "ge20_cells_seen_ge5": repeated >= 20,
        "ge14_distinct_days": days >= 14,
        "channel_coverage": bool(n) and standings["WC1"] + standings["WC3"] == n,
        "exclusion_rate_le_20pct": bool(denominator) and 5 * missing <= denominator,
    }
    frozen_roots = json.dumps(sorted(t.root for t in eligible), separators=(",", ":")).encode()
    return {
        "readiness": "READY" if all(checks.values()) else "NOT_READY",
        "failed": [k for k, passed in checks.items() if not passed],
        "rows": len(rows),
        "ordinary_completed": denominator,
        "eligible": n,
        "missing": missing,
        "excluded": len(rows) - n,
        "exclusions": dict(reasons),
        "provenance": dict(provenance),
        "standing": dict(standings),
        "families": dict(families),
        "minority": minority,
        "outcomes": dict(outcomes),
        "majority": majority,
        "s1_observations": cells.total(),
        "cells": len(cells),
        "repeated_cells": repeated,
        "distinct_days": days,
        "root_sha256": hashlib.sha256(frozen_roots).hexdigest(),
    }, eligible
