#!/usr/bin/env python3
"""Grade the shared-temporal-proprioception live witness (T4-T7).

    packet hash X
      = planner's VERIFIED temporal component X
      = synthesis's VERIFIED temporal component X
    both in the same owner episode.

Read-only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TRACES = Path("/home/rohit/maez/logs/traces")
PASSES = Path("/home/rohit/maez/logs/inference_passes.jsonl")
PLANNER = "brain_loop.tool_planner"
SYNTH = "focused_cognition.synthesis"
LABEL = "temporal_proprioception"


def main(baseline: int) -> int:
    day = sorted(TRACES.glob("*.jsonl"))[-1]
    rows = [json.loads(l) for l in day.read_text().splitlines() if l.strip()]
    fresh = [r for r in rows[baseline:] if r.get("temporal_proprioception")]
    if not fresh:
        print(f"no owner turn carrying a temporal packet yet "
              f"(rows={len(rows)}, baseline={baseline})")
        return 2
    t = fresh[0]
    ok = True

    def check(name, passed, detail=""):
        nonlocal ok
        ok = ok and passed
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    receipt = t["temporal_proprioception"]
    X = receipt.get("sha256", "")
    print(f"turn {t['created_at'][:19]}Z trace={t['trace_id'][:12]}")
    print(f"  user: {str(t.get('user_text'))[:70]!r}\n")

    print("T4 — the trace records the packet")
    check("sha256 recorded", bool(X), X[:32])
    check("clock fact retained", bool(receipt.get("clock_fact", {}).get("local_human")),
          receipt.get("clock_fact", {}).get("local_human"))
    check("runtime continuity retained",
          bool(receipt.get("runtime_continuity", {}).get("coverage")),
          receipt.get("runtime_continuity", {}).get("coverage"))

    passes = [json.loads(l) for l in PASSES.read_text().splitlines() if l.strip()]
    episode = None
    mine = []
    for p in passes:
        for c in p.get("declared_components") or []:
            if c.get("label") == LABEL and c.get("sha256") == X:
                mine.append(p)
                episode = episode or p.get("episode_id")
    by_producer = {}
    for p in mine:
        by_producer.setdefault(p.get("producer_id", ""), []).append(p)

    print("\nT5 — the planner received it, frame-addressed")
    pl = by_producer.get(PLANNER, [])
    check(f"{PLANNER} carries the component", bool(pl))
    if pl:
        comp = next(c for c in pl[0]["declared_components"] if c["label"] == LABEL)
        check("verified by unique containment", comp.get("verified") is True,
              f"occurrences={comp.get('occurrences')} msg{comp.get('message_index')}"
              f":{comp.get('message_role')} span=({comp.get('start')},{comp.get('end')})")
        check("hash matches the trace", comp.get("sha256") == X)

    print("\nT6 — synthesis received the same artifact")
    sy = by_producer.get(SYNTH, [])
    check(f"{SYNTH} carries the component", bool(sy))
    if sy:
        comp = next(c for c in sy[0]["declared_components"] if c["label"] == LABEL)
        check("verified by unique containment", comp.get("verified") is True,
              f"occurrences={comp.get('occurrences')} msg{comp.get('message_index')}"
              f":{comp.get('message_role')} span=({comp.get('start')},{comp.get('end')})")
        check("hash matches the trace", comp.get("sha256") == X)

    print("\nT7 — same owner episode")
    eps = {p.get("episode_id") for p in mine}
    check("both consumers in one episode", len(eps) == 1, str(eps))
    check("episode is an owner turn",
          all(p.get("episode_kind") == "owner_turn" for p in mine))

    print("\nT9 — out-of-scope stages did not receive it")
    strangers = [
        p.get("producer_id") for p in passes
        if any(c.get("label") == LABEL for c in p.get("declared_components") or [])
        and p.get("producer_id") not in (PLANNER, SYNTH)
    ]
    check("no other producer carries the packet", not strangers, str(strangers))

    print(f"\nVERDICT: {'SHARED TEMPORAL PROPRIOCEPTION SATISFIED' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 0))
