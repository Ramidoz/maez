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
