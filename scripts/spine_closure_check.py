#!/usr/bin/env python3
"""Read-only closure check for Action–Consequence Identity Spine V0.

Run when the first natural ordinary-life action has occurred after
activation (pid 851942, 2026-09-10 19:00:06). Reads sinks only; writes
nothing; never triggers an action.

For each ordinary-life root found after the activation mark it prints:
root minted → records carrying that root across the path → terminal
result → provenance → WC class → duplicate-root check → refused/failed
attempts carry no consequence.
"""
from __future__ import annotations

import datetime as _dt
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.actions.witness import (  # noqa: E402
    attempt_witnessed, executed_transitions, resolve_root, root_of, witness_class,
)

REPO = Path(__file__).resolve().parents[1]
ACTIVATION = _dt.datetime(2026, 9, 10, 19, 0, 6).timestamp()


def _jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def _ts(r: dict) -> float:
    for k in ("started_at", "timestamp", "ended_at"):
        if r.get(k):
            try:
                return float(r[k])
            except (TypeError, ValueError):
                pass
    return 0.0


def main() -> int:
    logs = REPO / "logs"
    receipts = _jsonl(logs / "execution_receipts.jsonl")
    sent = _jsonl(logs / "telegram_egress_sent.jsonl")
    decisions = _jsonl(logs / "telegram_egress_diagnostics.jsonl")
    caps = _jsonl(logs / "capability_access.jsonl")
    traces: list[dict] = []
    for f in sorted((logs / "traces").glob("*.jsonl")):
        traces += _jsonl(f)

    natural = [r for r in receipts + sent + caps
               if r.get("provenance_class") == "ordinary_life" and _ts(r) >= ACTIVATION]
    if not natural:
        print("NO natural ordinary-life root since activation. Keep waiting; do not manufacture one.")
        return 2

    roots = sorted({root_of(r) for r in natural} - {""})
    print(f"natural ordinary-life roots since activation: {len(roots)}\n")
    all_records = receipts + sent + decisions + caps + traces
    # audit / card corroboration
    corr: list[dict] = []
    for db, sql in (("audit_log.db", "SELECT request_id, action_root_id, outcome FROM audit_log WHERE action_root_id IS NOT NULL"),
                    ("pending_cards.db", "SELECT request_id, execution_root_id, status FROM pending_cards WHERE execution_root_id IS NOT NULL")):
        try:
            c = sqlite3.connect(f"file:{REPO/'memory'/db}?mode=ro", uri=True)
            for row in c.execute(sql):
                corr.append({"table": db, "request_id": row[0], "action_root_id": row[1], "status": row[2]})
            c.close()
        except Exception:
            pass
    all_records += corr

    ok = True
    for root in roots:
        recs = [r for r in all_records if root_of(r) == root]
        try:
            resolved = resolve_root(recs)
        except ValueError as e:
            print(f"[{root[:12]}] DUPLICATE ROOT PROBLEM: {e}")
            ok = False
            continue
        canonical = resolved.canonical or next((r for r in recs if r.get("schema_version") == "telegram-egress-sent-v1"), None)
        term = canonical or {}
        wc = witness_class(acted=term, sensed=term) if term else None
        completed = bool(term.get("execution_completed"))
        print(f"[{root[:12]}] records={len(recs)} kinds={sorted({r.get('schema_version') or r.get('table') or ('trace' if 'trace_id' in r else '?') for r in recs})}")
        print(f"    action={term.get('action') or term.get('message_kind')} status={term.get('result_status')} completed={completed} "
              f"returncode={term.get('returncode')} provenance={term.get('provenance_class')} turn_root={'' if not term.get('turn_root_id') else term['turn_root_id'][:12]}")
        print(f"    attempt_witnessed={attempt_witnessed(term)} witness_class={wc} in_executed_population={bool(executed_transitions([term]))}")
        if not completed and wc is not None:
            print("    VIOLATION: unexecuted attempt carries a witness class"); ok = False
        if term.get("provenance_class") != "ordinary_life":
            print("    VIOLATION: provenance is not ordinary_life"); ok = False
        if resolved.corroboration:
            print(f"    corroboration: {len(resolved.corroboration)} record(s) collapsed onto the one root")
    print("\nRESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
