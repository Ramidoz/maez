#!/usr/bin/env python3
"""Grade R10 — the runtime-continuity crossing, on a natural owner turn.

    persisted boundary history -> owner-gap fold -> trace.runtime_continuity
    -> the model-visible block

Read-only. Exits non-zero if any link fails.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, "/home/rohit/maez")
from dotenv import load_dotenv  # noqa: E402

load_dotenv("/home/rohit/maez/config/.env")
from core.body import runtime_presence as rp  # noqa: E402

TRACES = Path("/home/rohit/maez/logs/traces/2026-09-02.jsonl")


def main(baseline: int) -> int:
    rows = [json.loads(l) for l in TRACES.read_text().splitlines() if l.strip()]
    fresh = [r for r in rows[baseline:] if r.get("runtime_continuity")]
    if not fresh:
        print(f"no owner turn carrying runtime_continuity yet "
              f"(rows={len(rows)}, baseline={baseline})")
        return 2
    t = fresh[0]
    ok = True

    def check(name, passed, detail=""):
        nonlocal ok
        ok = ok and passed
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    stored = t["runtime_continuity"]
    print(f"first natural owner turn after activation: {t['created_at'][:19]}Z "
          f"trace={t['trace_id'][:12]}")
    print(f"  user_text: {str(t.get('user_text'))[:70]!r}\n")

    print("L1 — persisted boundary history")
    boundaries = rp.read_boundaries()
    starts = [b for b in boundaries if b.get("event") == "instance_start"]
    check("boundary log has instance_start records", bool(starts), f"{len(starts)} records")

    print("\nL2 — the fold is derived from that history")
    anchor = stored.get("since") or None
    refold = rp.summarize_since(anchor).to_dict() if anchor else \
        rp.summarize_since(None).to_dict()
    check("re-folding the durable history reproduces the stored summary",
          refold == stored,
          "identical" if refold == stored else f"stored={stored} refold={refold}")
    check("coverage recorded", bool(stored.get("coverage")), stored.get("coverage"))
    check("anchor recorded", bool(stored.get("anchor_available")) or anchor is None,
          f"since={stored.get('since')}")

    print("\nL3 — the block is a pure function of the summary")
    summary = rp.OwnerGapContinuity(**stored)
    rendered = "\n".join(rp._describe_owner_gap(summary))
    check("block renders from the stored summary", bool(rendered))
    check("fixed-size block", len(rendered.splitlines()) == 8,
          f"{len(rendered.splitlines())} lines")
    if stored.get("coverage") == "incomplete":
        check("incomplete coverage publishes no interval total",
              "offline total: unknown" in rendered)
    print("    rendered:")
    for line in rendered.splitlines():
        print(f"      {line}")

    print("\nL4 — one source feeds both (structural)")
    src = Path("/home/rohit/maez/daemon/maez_daemon.py").read_text()
    calls = [n for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "_rp_block"]
    check("exactly one _rp_block call", len(calls) == 1, f"{len(calls)} call(s)")
    check("appended to sys_prompt", 'sys_prompt += "\\n\\n" + _runtime_presence_block' in src)
    check("reused for the body packet",
          '{_runtime_presence_block}\\n\\n{_body_evidence_block}' in src)

    print(f"\nVERDICT: {'R10 SATISFIED' if ok else 'R10 FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 43))
