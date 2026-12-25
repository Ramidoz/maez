# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Read-only calibration & disagreement summary for Intake Shadow telemetry.

Strictly read-only (Decision 12 / ADR 0012): never rewrites or deletes lines in
intake_shadow.jsonl, gracefully counting and skipping corrupt/partial lines.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
from typing import Any


# Closed report vocabulary. Never print arbitrary keys or values from historical
# telemetry, even when a debug or corrupt row supplies a new category.
_TURN_KINDS = {
    "commitment_response",
    "boundary",
    "continuity_reference",
    "recall_request",
    "search_request",
    "topic_shift",
    "ordinary",
    "ambiguous",
}
_AGREEMENT_AXES = {"commitment_response", "boundary", "continuity", "recall", "search"}


def default_intake_shadow_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "maez" / "intake_shadow.jsonl"


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 1)
    idx = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 1)


def summarize_intake_shadow(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else default_intake_shadow_path()
    total_lines = 0
    valid_rows = 0
    corrupt_lines = 0
    statuses: Counter[str] = Counter()
    turn_kinds: Counter[str] = Counter()
    commitment_with_offer = 0
    commitment_without_offer = 0
    agreements: dict[str, dict[str, int]] = {}
    latencies: list[float] = []
    observations = dict(
        correction_present=0,
        correction_null_or_abstain=0,
        antecedent_resolved=0,
        context_complete=0,
    )

    if target.exists():
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                total_lines += 1
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    rec = json.loads(stripped)
                except Exception:
                    corrupt_lines += 1
                    continue
                if not isinstance(rec, dict):
                    corrupt_lines += 1
                    continue
                valid_rows += 1
                status = str(rec.get("status") or "unknown")
                statuses[status] += 1
                if rec.get("context_complete") is True:
                    observations["context_complete"] += 1
                # Exclude failed judge calls (timeout/backend_error/parse_error/judge_busy)
                # from agreement, turn-kind, and latency summaries so errors never skew metrics.
                if status != "ok":
                    continue
                # Missing fields on historical or disabled rows are not abstentions.
                if rec.get("correction_present") is True:
                    observations["correction_present"] += 1
                    if rec.get("antecedent_resolved") is True:
                        observations["antecedent_resolved"] += 1
                elif rec.get("correction_present") is False:
                    observations["correction_null_or_abstain"] += 1
                lat = rec.get("latency_ms", rec.get("faculty_latency_ms"))
                if (
                    isinstance(lat, (int, float))
                    and not isinstance(lat, bool)
                    and math.isfinite(lat)
                ):
                    latencies.append(float(lat))
                fr = rec.get("faculty_read")
                if isinstance(fr, dict):
                    tk = str(fr.get("turn_kind") or "unknown")
                    turn_kinds[tk if tk in _TURN_KINDS else "unknown"] += 1
                    if tk == "commitment_response":
                        if rec.get("pending_offer") is not None:
                            commitment_with_offer += 1
                        else:
                            commitment_without_offer += 1
                ag = rec.get("agreements")
                if isinstance(ag, dict):
                    for cat, verdict in ag.items():
                        if cat not in _AGREEMENT_AXES or verdict not in (
                            "agree",
                            "disagree",
                            "n_a",
                        ):
                            continue
                        bucket = agreements.setdefault(cat, {"agree": 0, "disagree": 0, "n_a": 0})
                        bucket[verdict] += 1

    latencies.sort()
    return {
        "total": valid_rows,
        "ok": statuses["ok"],
        "timeout": statuses["timeout"],
        **observations,
        "path": str(target),
        "total_lines": total_lines,
        "valid_rows": valid_rows,
        "corrupt_lines": corrupt_lines,
        "statuses": dict(statuses),
        "turn_kinds": dict(turn_kinds),
        "commitment_response_offer_split": {
            "with_pending_offer": commitment_with_offer,
            "without_pending_offer": commitment_without_offer,
        },
        "agreements": agreements,
        "latency_ms": {
            "count": len(latencies),
            "p50": _percentile(latencies, 50.0),
            "p95": _percentile(latencies, 95.0),
            "max": round(latencies[-1], 1) if latencies else None,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only summary of Intake Shadow telemetry")
    parser.add_argument("--path", type=str, default=None, help="Path to intake_shadow.jsonl")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    args = parser.parse_args(argv)
    report = summarize_intake_shadow(args.path)
    # No path, arbitrary keys, or values from old debug rows on either CLI surface.
    counts = {
        key: report[key]
        for key in (
            "total",
            "ok",
            "timeout",
            "correction_present",
            "correction_null_or_abstain",
            "antecedent_resolved",
            "context_complete",
            "corrupt_lines",
        )
    }
    latency = report["latency_ms"]
    tables = {
        key: report[key] for key in ("turn_kinds", "commitment_response_offer_split", "agreements")
    }
    if args.json:
        print(json.dumps(dict(counts, latency_ms=latency, **tables), indent=2, sort_keys=True))
    else:

        def show(values):
            return " ".join(f"{key}={count}" for key, count in sorted(values.items()))

        print(show(counts))
        print(f"latency_ms p50={latency['p50']} p95={latency['p95']}")
        print("Turn kinds", show(tables["turn_kinds"]))
        print("Commitment split", show(tables["commitment_response_offer_split"]))
        print("Agreements")
        for axis, values in sorted(tables["agreements"].items()):
            print(f"  {axis:22s} {show(values)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
