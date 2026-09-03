#!/usr/bin/env python3
"""Grade M10 — the focused-recall temporal address chain, on a natural turn.

    stored timestamp -> recall item memory_time -> renderer-v2 date/age
    -> prompt-delivery receipt -> synthesis wire input

Read-only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TRACES = Path("/home/rohit/maez/logs/traces")


def main(baseline: int) -> int:
    day = sorted(TRACES.glob("*.jsonl"))[-1]
    rows = [json.loads(l) for l in day.read_text().splitlines() if l.strip()]
    fresh = []
    for r in rows[baseline:]:
        for rec in r.get("prompt_delivery_receipts") or []:
            if rec.get("disposition") != "used":
                continue
            if any(i.get("memory_time") for i in rec.get("items") or []):
                fresh.append((r, rec))
                break
    if not fresh:
        print(f"no owner turn yet with memory_time in the receipt "
              f"(rows={len(rows)}, baseline={baseline})")
        return 2
    t, rec = fresh[0]
    ok = True

    def check(name, passed, detail=""):
        nonlocal ok
        ok = ok and passed
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    print(f"turn {t['created_at'][:19]}Z trace={t['trace_id'][:12]}")
    print(f"  user: {str(t.get('user_text'))[:70]!r}")
    mem = [i for i in rec["items"]
           if i.get("source_type") in ("memory_context", "memory_evidence")]
    print(f"  memory items delivered: {len(mem)}\n")

    print("M10 — every memory item carries a temporal address")
    missing = [i["local_label"] for i in mem if not i.get("memory_time")]
    check("no memory item lacks memory_time", not missing, str(missing))
    empty = [i["local_label"] for i in mem
             if (i.get("memory_time") or {}).get("coverage") not in
             ("known", "unknown", "permanent")]
    check("every coverage is explicit", not empty, str(empty))

    known = [i for i in mem if (i.get("memory_time") or {}).get("coverage") == "known"]
    print(f"\n  coverage breakdown:")
    for cov in ("known", "permanent", "unknown"):
        n = sum(1 for i in mem if (i.get("memory_time") or {}).get("coverage") == cov)
        print(f"    {cov:10s} {n}")
    check("at least one item has a real date", bool(known),
          f"{len(known)} dated")
    for i in known[:4]:
        mt = i["memory_time"]
        print(f"    {i['local_label']:>4} {i['source_type']:16s} "
              f"date={mt.get('local_date')} age={mt.get('age_at_current_turn')!r}")

    print("\n  no match provenance on an ordinary retrieval")
    leaked = [i["local_label"] for i in mem
              if "method" in (i.get("memory_time") or {})]
    check("memory_time carries no match metadata", not leaked, str(leaked))

    print(f"\nVERDICT: {'TEMPORAL ADDRESS SATISFIED' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 0))
