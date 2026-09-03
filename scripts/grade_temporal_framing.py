#!/usr/bin/env python3
"""Grade F7 — both temporal frames explicit on a natural owner turn."""
from __future__ import annotations

import json
import sys
from pathlib import Path

TRACES = Path("/home/rohit/maez/logs/traces")


def main(baseline: int) -> int:
    day = sorted(TRACES.glob("*.jsonl"))[-1]
    rows = [json.loads(l) for l in day.read_text().splitlines() if l.strip()]
    for r in rows[baseline:]:
        for rec in r.get("prompt_delivery_receipts") or []:
            if rec.get("disposition") != "used":
                continue
            mem = [i for i in rec.get("items") or []
                   if (i.get("memory_time") or {}).get("coverage") == "known"]
            if not mem or "elapsed_seconds" not in (mem[0].get("memory_time") or {}):
                continue
            ok = True

            def check(name, passed, detail=""):
                nonlocal ok
                ok = ok and passed
                print(f"  [{'PASS' if passed else 'FAIL'}] {name}"
                      + (f" — {detail}" if detail else ""))

            print(f"turn {r['created_at'][:19]}Z trace={r['trace_id'][:12]}")
            print(f"  user: {str(r.get('user_text'))[:60]!r}")
            print(f"  dated memory items: {len(mem)}\n")
            print("F7 — both frames present and distinct")
            check("every dated item carries elapsed_seconds",
                  all("elapsed_seconds" in (i["memory_time"] or {}) for i in mem))
            check("every dated item carries a local_date",
                  all((i["memory_time"] or {}).get("local_date") for i in mem))
            short = [i for i in mem
                     if isinstance((i["memory_time"] or {}).get("elapsed_seconds"), float)
                     and i["memory_time"]["elapsed_seconds"] < 72 * 3600]
            bad = [i["local_label"] for i in short
                   if "h" not in i["memory_time"]["age_at_current_turn"]
                   and "m" not in i["memory_time"]["age_at_current_turn"]]
            check("sub-72h items render in hours, not floored days",
                  not bad, f"{len(short)} short items, offenders {bad}")
            for i in mem[:5]:
                mt = i["memory_time"]
                print(f"    {i['local_label']:>4} local_date={mt['local_date']} "
                      f"elapsed={mt['age_at_current_turn']!r} "
                      f"secs={mt['elapsed_seconds']}")
            print(f"\nVERDICT: {'TEMPORAL FRAMING SATISFIED' if ok else 'FAILED'}")
            return 0 if ok else 1
    print(f"no owner turn yet carrying elapsed_seconds (rows={len(rows)})")
    return 2


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 0))
