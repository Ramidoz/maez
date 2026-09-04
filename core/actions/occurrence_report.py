# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""A read-only report of what cognition occurred during an interval.

Maez may invoke this through the ordinary planner. It is deliberately NOT
injected: the substrate does not decide when Maez should think about its own
history, any more than it should decide when Maez searches.

    metadata and promotion status only

Exact archived cognition content is NOT reachable from here and must stay
that way until candidate-delivery governance permits it. This organ reads
identities, times, producers, output lengths, recoverability and promotion
decisions. It never reads the archived bytes, so it cannot leak them.

Absence is reported as absence: a pass with no recorded decision is
`unknown`, never `not_promoted`; a pass whose bytes were not preserved is
`unrecoverable`, and nothing here reconstructs what a hash cannot recreate.

Pre-registered at docs/superpowers/specs/2026-09-04-autobiographical-access-PREREGISTRATION.md.
"""
from __future__ import annotations

import json
from pathlib import Path

_MAX_ROWS = 40


def _read(path) -> list:
    if path is None:
        return []
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    return out


def _logs_dir() -> Path:
    from core.infra import paths as _paths

    return Path(_paths.logs_dir())


def occurrence_interval_report(*, since: str, until: str, passes_path=None,
                               archive_path=None, decisions_path=None) -> str:
    """Counts and per-pass metadata for the interval. Never archived text."""
    base = None
    if passes_path is None or archive_path is None or decisions_path is None:
        base = _logs_dir()
    passes_p = passes_path if passes_path is not None else base / "inference_passes.jsonl"
    arch_p = archive_path if archive_path is not None else base / "occurrence_archive.jsonl"
    dec_p = decisions_path if decisions_path is not None else base / "promotion_decisions.jsonl"

    passes = _read(passes_p)
    archived_rows = _read(arch_p)
    # Identities only. The archived bytes are deliberately not touched.
    archived_pass_ids = {r.get("seen_pass_id") for r in archived_rows}
    archive_seen = sorted(r.get("seen_at", "") for r in archived_rows if r.get("seen_at"))
    coverage_begins_at = archive_seen[0] if archive_seen else ""

    from core.cognition.occurrence_archive import interval_report

    rep = interval_report(passes=passes, sink_path=arch_p, decisions_path=dec_p,
                          since=since, until=until)
    rows = rep["passes"]
    counts = rep["counts"]

    lines = [f"interval {since} → {until}"]
    if coverage_begins_at:
        lines.append(f"coverage_begins_at: {coverage_begins_at}")
    if not rows:
        lines.append("no recorded passes in this interval")
        if coverage_begins_at and until < coverage_begins_at:
            lines.append("this interval precedes occurrence coverage; "
                         "absence here is not evidence that nothing happened")
        return "\n".join(lines)

    lines.append(
        "counts: passes={passes} substantive={substantive} recoverable={recoverable} "
        "promoted={promoted} not_promoted={not_promoted} "
        "promotion_unknown={promotion_unknown}".format(**counts)
    )
    lines.append("")
    lines.append("pass_id | started | producer | chars | recoverability | promotion | reason")
    for r in rows[:_MAX_ROWS]:
        reasons = ",".join(r.get("promotion_reasons") or []) or "-"
        lines.append(
            f"{r['pass_id']} | {r['started_at_wall']} | {r['producer_id']} | "
            f"{r['output_chars']} | {r['content_recoverability']} | "
            f"{r['promotion_status']} | {reasons}"
        )
    if len(rows) > _MAX_ROWS:
        lines.append(f"… {len(rows) - _MAX_ROWS} further passes not listed")
    # Stated rather than implied: the bytes exist and are not on offer here.
    lines.append("")
    lines.append("archived cognition text is not exposed by this report")
    _ = archived_pass_ids  # identity set, retained for future coverage checks
    return "\n".join(lines)
