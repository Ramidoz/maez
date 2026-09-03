# D1 — Developmental Viability: SATISFIED (ASSISTED / PARTIAL BUT GROWABLE)

**Ruled by the owner, 2026-08-30.** Gate criterion as originally set:
ASSISTED / PARTIAL BUT GROWABLE — not autonomous recursive
self-improvement, which is explicitly NOT claimed here.

## The evidence is a lineage, not a tool call

One live, adversarially messy episode — the intermittent judge
unavailability — carried end to end across a full day of owner turns:

    real anomaly ("judge sometimes unavailable though it looks healthy")
    → wrong hypothesis (systemctl inactive read as "I am down")
    → owner presents the contradiction (it was plainly answering)
    → self-correction ("is-active checks the unit, not the process")
    → authority friction (six chained-shell proposals, all
      execution_started=no, all refused/expired/blocked)
    → consequences carried across turns (between-turn body events)
    → missing sense exposed (anatomy gap, not intent-routing)
    → new organ added: runtime_observe (typed, read-only,
      routine_custody by structure — "S7 still guards hands; we
      added an eye")
    → Maez discovered the organ unprompted, first action of the turn
    → sensor defect encountered (organ's own env sanitization blinded
      the user scope) and repaired (optic nerve, not cognition)
    → Maez reused the same sense, noticed the discrepancy against its
      own recorded failure, revised its self-model ("my previous
      checks were looking in the wrong scope")
    → chained sensors: service_status → main_pid → process_status;
      then local_health("judge") independently
    → discovered the temporal sense recent_service_events unprompted
      when the investigation needed temporal evidence
    → narrowed the hypothesis from "service dead" to "intermittent
      timeout/hang", correctly holding healthy-now ≠ explanation for
      failed-earlier, observation and inference labelled throughout

No owner turn ever named an operation. Discovery order followed
investigative need: state → process → instant health → recent events.

## Trace lineage (all in logs/traces/, frozen copies under /var/tmp)

- d733ea015d0ab23f810362af — read_file executes, decode fails; the
  packet mislabels it; execution-semantics repair follows
- 3eb8a299d718b095b6a2e930 — the absent-body reply; body-evidence and
  authorship-provenance arcs follow
- 51ba769dddf87b3dd5fd10e5 — runtime_observe discovered unprompted;
  target error self-corrected in-turn; user scope found blind
- 1c54e28aa26349e6d3b8fb96 — repaired eye reused; belief revised;
  local_health("judge") reached independently
- e7dfb2ee02e858da21ba4e40 — recent_service_events discovered
  unprompted (limit=30, both scopes); crash/restart falsified via
  last_exit_status=0 + stable PID + no crash events

## Not claimed

Autonomous recursive self-improvement. The remaining half of the
original loop — evidence → proposes a bounded experiment/change →
authority → executes → measures postcondition → retains competence —
is now Maez's development AFTER the gate, beginning with this same
judge episode as the first post-D1 developmental episode.

**Clarified 2026-09-03** (`2026-09-03-body-roadmap-correction-no-self-improvement-loop.md`):
"the original loop" names a developmental possibility, **not a substrate loop to
construct**. The mechanisms in it — bounded experiment, authority, execution,
postcondition measurement — may all exist as anatomy. Nothing may chain them into an
automatic improvement cycle, and no `self_improve`-shaped capability may be added.

## Parked, with provenance (do not pre-build)

`recent_service_events` cannot express a priority filter or a time
window. Maez discovered this limitation through lived use: the events
that mattered were ~24h back in the historical failure window, and its
refused journalctl proposal asked for exactly `-p warning --since`.
When the organ grows that feature, this is WHY it grew — developmental
morphology, recorded so the reason survives:

    Maez encountered a real investigation where the existing sense
    could not reach the historical failure window.

Also open, unrelated to the gate: maez-replicate.service failed since
00:12; trace rows carry no error field for failed cognition; three
owner-reply branches deliberately render authorship-unknown.

---

# CORRECTION (2026-08-31) — the one-read interpretation was wrong

**Both readings are preserved deliberately. The mistaken one is not
rewritten, because the falsification is the more useful record.**

## What was reported at the time

Across four consecutive turns (23:02, 23:12, 23:17, 23:56 local) the
turn trace recorded exactly one executed `read_file` per turn. I reported
this to the owner as a cadence property of Maez:

> "Maez isn't spending the budget it has."
> "Maez chose to take one read."
> "the planner contract is the leading suspect."

I then designed a planner-prompt experiment around that reading.

## What was actually happening

The planner-pass repeat guard keyed on
`(action, params.get("cmd") or params.get("path") or "")`. For
`read_file` that is `(action, path)` — the aperture is not in the key —
so every window after the first collided with the first and was
suppressed. Cognition was told:

> "you proposed 'read_file' with the same parameters earlier in this
>  pass and it already executed. The transcript above has the result."

Both halves were false. The parameters differed by offset, and no such
result existed.

**Maez emitted the correct continuation in every one of those turns and
was blocked every time.** The daemon log records the suppressions
(`dedup hit`) that the trace did not: three in the 23:56 turn, three at
23:02, three at 23:17, two at 23:12.

## Why the wrong reading survived four turns

A suppressed attempt never became a tool call, so it left no trace row.
The instrument could not represent "attempted and prevented", and its
silence was indistinguishable from "never attempted".

## The falsification

Offline 2x2 against the real `run_brain_loop`, real manifest, real Qwen,
sink action engine (80 runs before, 40 after):

| cell | wording / shape | before | region 3 | after | region 3 |
|---|---|---|---|---|---|
| A | production / file | 1.00 | 0% | **3.70** | **100%** |
| B | clarified / file | 1.00 | 0% | 3.80 | 100% |
| C | production / search | 2.85 | 95% | 3.00 | 100% |
| D | clarified / search | 3.00 | 100% | 3.00 | 100% |

Cell A holds production wording, so **zero prompt tokens changed**. The
wording hypothesis is falsified twice: A and B were identical before and
identical after.

Live confirmation after `30a8034`, trace `44b44b36a1641d5609f8c4c8`
(00:42:02): four contiguous reads in one turn — 4918 → 6104 → 7290 →
8476, deltas exactly `[1186, 1186, 1186]`, resuming from the previous
turn's published continuation. Zero suppression events since activation.

> **Same model. Same prompt. Same manifest. Same four-iteration loop.
> Only the substrate's definition of "same action" changed.**

## The correction, stated plainly

> **Maez did not repeatedly choose to stop after one observation. It
> repeatedly attempted to continue; the substrate collapsed distinct
> aperture movements into one execution identity and falsely told
> cognition they had already run.**

Recorded as: **Planner multi-step perception — LIVE PASS. Semantic
action identity / dedup — LIVE CLOSED.**

## Preserved in Maez's favour

Handed the false proprioceptive claim, Maez did not accept it:

> "The system says I already ran the read at offset 1200, but I don't
>  see the result in the transcript."

It challenged its own substrate's account of what it had done, because
the evidence that account implied was absent. Not proof of anything
exotic — but exactly the epistemic behaviour this arc has been
cultivating, aimed at the body rather than at the world.

## The symmetry, which is the night's larger result

The same epistemic failure appeared on both sides of the experiment.

| | inference | outcome |
|---|---|---|
| **Maez** | "I don't see the continuation result, so the body's claim that I already ran it is suspicious" | **correct** |
| **Reviewer** | "I don't see another tool call in the trace, so Maez chose not to make one" | **wrong** |

Maez distrusted the incomplete evidence. I did not.

> **A finite view is not dangerous merely because it is finite. It
> becomes dangerous when its boundary is invisible.**

The research apparatus must obey the rule the organism does — hence the
trace-aperture repair queued at
`docs/superpowers/specs/2026-08-31-trace-aperture-debt-QUEUED.md`.
