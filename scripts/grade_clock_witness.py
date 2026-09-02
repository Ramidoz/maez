#!/usr/bin/env python3
"""Grade P8 — proactive current-time proprioception, on a natural inference.

Two links, because the inference pass keeps only hashes of the wire input:
  1. the clock block is in the assembled prompt (structural, tested offline)
  2. the assembled prompt IS the wire prompt (prompt_sha256 == the pass's
     msg0:user component sha256)

Read-only. Prints a verdict per check; exits non-zero if any fails.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TRANSITIONS = Path("/home/rohit/maez/logs/proactive_speech_transitions.jsonl")
PASSES = Path("/home/rohit/maez/logs/inference_passes.jsonl")


def rows(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def main(baseline: int) -> int:
    trs = rows(TRANSITIONS)
    fresh = trs[baseline:]
    if not fresh:
        print(f"no proactive inference yet (rows={len(trs)}, baseline={baseline})")
        return 2
    t = fresh[0]
    ok = True

    def check(name: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and passed
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}{(' — ' + detail) if detail else ''}")

    print(f"first natural proactive inference after activation:")
    print(f"  cycle={t.get('cycle')} decision={t.get('decision')} "
          f"candidate={t.get('candidate_id')} transition={t.get('transition_id')}")

    cf = t.get("clock_fact") or {}
    print("\nP8a — the packet reached the receipt")
    check("clock_fact present", bool(cf), json.dumps(cf))
    for field in ("observed_at_utc", "local_iso", "local_human",
                  "timezone_name", "utc_offset", "provenance"):
        check(f"{field} non-empty", bool(str(cf.get(field, "")).strip()))

    print("\nP8b — it agrees with the host clock at assembly time")
    aperture = t.get("context_aperture") or {}
    observed_at = aperture.get("context_observed_at")
    if cf.get("observed_at_utc") and observed_at:
        clock = datetime.fromisoformat(cf["observed_at_utc"])
        assembly = datetime.fromisoformat(observed_at)
        delta = abs((clock - assembly).total_seconds())
        check("clock read within 120s of window observation", delta <= 120,
              f"{delta:.1f}s apart (clock {clock:%F %T}Z, window {assembly:%F %T}Z)")
        local = datetime.fromisoformat(cf["local_iso"])
        check("local_iso is the same instant as observed_at_utc",
              local.astimezone(timezone.utc) == clock,
              f"local {local:%F %I:%M %p %Z}")
    else:
        check("timestamps available", False)

    print("\nP8c — assembled is sent (hash identity with the wire)")
    ph = t.get("prompt_sha256") or ""
    check("prompt_sha256 recorded", bool(ph), ph[:32])
    match = None
    for p in rows(PASSES):
        for comp in p.get("input_components") or []:
            if comp.get("sha256") == ph:
                match = (p, comp)
                break
        if match:
            break
    check("a wire component carries that exact hash", match is not None,
          f"pass {match[0]['pass_id']} {match[1]['label']} "
          f"{match[1]['chars']} chars @ {match[0]['started_at_wall']}"
          if match else "no inference pass has this input component")
    if match:
        check("the matching pass is the proactive one",
              "rewrite" in str(match[0].get("purpose", "")),
              str(match[0].get("purpose")))

    print(f"\nVERDICT: {'P8 SATISFIED' if ok else 'P8 FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 66))
