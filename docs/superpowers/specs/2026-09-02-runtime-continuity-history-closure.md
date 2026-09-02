# Runtime continuity history — R1–R9 CLOSED, R10 armed

Pre-registration `ab081b2`. Build `d15f523`, honesty fix `86fd712`. Incident frozen at
`b1bacb4` and left unchanged. Activated: pid 2828 → 21843 → 23522.

## Grade

| # | Check | Result |
|---|---|---|
| R1 | every `begin_instance()` appends; organ never rewrites/truncates | PASS (AST: append mode present, no `"w"` mode anywhere in the organ) |
| R2 | N instances leave N records, short ones included | PASS |
| R3 | summary derived from ALL boundaries in the interval, mechanically | PASS |
| R4 | fixed size — same line count for 1 break and 50 | PASS |
| R5 | uncertainty not collapsed | PASS (bounded breaks add to the upper bound only; lower bound stays 0) |
| R6 | frozen replay of the incident | **literal expectation FAIL — principled amendment accepted** (see below) |
| R7 | rendering does not understate | PASS (`119.867s` → `1m 59s`, was `1m`) |
| R8 | no anchor says so instead of pretending | PASS |
| R9 | flag off → empty; immediate-boundary lines survive | PASS |
| R10 | live, first natural owner turn | **ARMED** — see the crossing below |

147 tests green across the organ, its consumers, ancestry and the trace harness.

## R6 — literal expectation FAILED; amendment accepted on the merits

**Graded FAIL, not PASS.** The pre-registered literal was `~3h 17m`. The implementation
deliberately produces `~3h 18m`. The string did not pass and is not recorded as though
it did.

The amendment is accepted because the underlying invariant is the stronger one:

> An upper bound is rounded OUTWARD, never understated.

The interval is unchanged — 11839 s = 197.32 min. Flooring gave 197 min (3h 17m);
ceiling gives 198 min (3h 18m). For a bound on an absence, understating is the one
direction that lies, so ceiling is the truthful choice and the pre-registration was
written against the older, floor-based rendering.

Recorded this way so pre-registration honesty survives: a check whose literal
expectation failed is not laundered into a PASS by the fact that the design got better.

Frozen replay output:

```
- since your previous message (10:44):
    runtime instances started: 2
    continuity breaks: 2
    longest absence: at most ~3h 18m (start unknown)
    most recent absence: at most ~1m 59s (start unknown)
    offline total: at least 0s, at most ~3h 20m
    coverage: bounded — 2 break(s) with unknown stop time
- continuous presence across that interval: no
```

Against the old organ's `offline interval: at most ~1m`.

## Two defects the dry-run caught before any live turn

**The same erasure in a new dress.** With coverage `incomplete`, the block still printed
`longest absence: ~0s` and `offline total: at least 0s, at most ~0s`. Those bound the
*recorded portion* and say nothing about the rest of the interval — a small true number
standing in for an interval it does not cover, which is precisely the defect being
repaired. Under incomplete coverage longest and total now read
`unknown — history begins after that message`, counts are marked `(recorded)`, and the
most recent break is still reported because that one genuinely is known.

**A sub-second floor.** `_human(0.99891)` returned `0s`. A sub-second gap is not no gap;
it renders `<1s`.

## What was deliberately not done

**No backfill.** The boundary log started empty at 14:30 and is never reconstructed from
`inference_passes.jsonl` or anywhere else. Until it reaches back past an owner turn,
that turn reports `coverage: incomplete` — visible right now on the live system, and
correct. Reconstruction is never disguised as continuity.

**No rule against the phrase.** "I've been holding the line in the background" while the
body says `continuous presence: no` remains a cognition failure over correct body
evidence. Nothing forbids it. If it recurs against a truthful block, that is genuinely
on cognition and gets its own trace.

**The witness is unchanged.** `b1bacb4` and its evidence directory stand as recorded.

## R10 — what will be graded, registered before the evidence

Only the actual crossing. The next natural owner turn is a **seam witness**; it is not
required to recreate a 3h17m absence, because multi-boundary behaviour is already
proven offline against the frozen witness.

```
persisted boundary history
   → owner-gap fold
      → trace.runtime_continuity
         → the model-visible runtime-continuity block
```

- **L1** `memory/runtime_boundaries.jsonl` read fresh contains the instance_start
  records for this runtime.
- **L2** Re-folding that history at the turn's anchor reproduces the turn's stored
  `trace.runtime_continuity` **exactly**, field for field. This is what proves the
  summary came from durable history rather than from the state file's single
  predecessor.
- **L3** The block rendered from that summary is byte-identical to `current_block()`
  for the same anchor — the block is a pure function of the summary.
- **L4** One source feeds both the planner prompt and the body packet.

**L4 is structural, not a byte-witness of the wire.** The system prompt is one of
several components and the pass record keeps only its hash, so containment is proven by
AST (a single `_rp_block` call, appended to `sys_prompt`, reused for the body packet)
rather than by recovering the sent text. Stated here rather than implied.

Grader: `scripts/grade_continuity_witness.py`. Watcher: `/var/tmp/continuity-witness`,
trace baseline 43.

## Stage 2

Epoch 5 terminated uninterpreted and unpooled (0 attempts, 0 speaks). Epoch 6 arms only
after R10 is witnessed. Support-gate Attempt 2 independent and still armed.
