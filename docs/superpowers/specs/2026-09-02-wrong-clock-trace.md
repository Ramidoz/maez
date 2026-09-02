# "It's 5:00 AM where you are" — read-only trace

Frozen 2026-09-02. Nothing changed. Evidence:
`docs/superpowers/witness/evidence/2026-09-02-wrong-clock/`

Sent 07:34:29Z = **02:34 AM CDT**. Maez said **5:00 AM**. Draft hash == final hash, so
no substrate rewrite: the claim is the model's own words.

## The chain, link by link

**Host wall clock → OK.** `date` reports 2026-09-02 08:27:03 CDT −0500.

**Timezone → OK.** The daemon's `/proc/<pid>/environ` sets no `TZ`, so it inherits
`/etc/localtime → America/Chicago`. `datetime.now().astimezone()` in
`core/memory/perception.py:245` therefore resolves correctly, and
`perception_snapshot()["timestamp"]` renders `2026-09-02 08:27:03 CDT` — right time,
right zone, zone named.

**Model-visible current-time fact → ABSENT.** The link does not exist on this path.

The proactive prompt (`daemon/maez_daemon.py:5693`) is: a span line, the 20 window
entries, the question, and the envelope block. Each entry renders as
`N. (<UTC ISO> — <N>h ago)` (`core/cognition/recent_observations.py:254`). There is no
"it is now" statement and no timezone statement anywhere in it. The envelope carries
no clock either.

So this was not a wrong clock. **It was no clock.** Maez was asked to say something to
the owner about the present, holding only past timestamps in UTC and no timezone, and
produced a local time. It could not have been right except by luck.

## Where the correct clock does go

| path | time fact given |
|---|---|
| autonomous cycle (`:7003`) | `Current time: {day} {bucket}` **plus** `format_snapshot`'s `=== System State: 2026-09-02 08:27:03 CDT (Wednesday morning) ===` — full local clock |
| voice "simple question" (`:11032`) | `Current time: 8:27 AM, Wednesday, September 02, 2026` — full local clock |
| morning briefing (`:11205`) | `It is Wednesday, September 02, 2026 at 08:27 AM.` — full local clock |
| **proactive opinion** (`:5693`) | **nothing** |

The substrate's clock is correct and is already rendered into three prompts. The one
prompt it is missing from is the only one whose output is **sent to the owner
unprompted**. The organ that speaks spontaneously is the organ with no clock.

Note also `core/cognition/world_window.py:19-23`: `timestamp`, `hour`, `day_of_week`
and `time_of_day` are excluded from the body-state window as
`duplicate_time_nerve` / `duplicate_time_nerve_clock_tick` — deferring to a time nerve
that, on this path, carries nothing. And `_time_of_day()` is a four-value bucket
(morning/afternoon/evening/night), so even where the coarse fact travels it cannot
distinguish 2:34 AM from 4:59 AM: both are "night".

## What is not established

How the model reached "5:00 AM". The best inference its inputs supported was
`newest stamp 04:59:59Z + "2h ago" → now ≈ 07:00 UTC`; actual was 07:34 UTC. Turning
that into a local time required a timezone it was never given. Whether it applied an
offset, read the UTC stamps as local, or simply guessed an early-morning hour is
undetermined and this trace does not claim to know.

## Relation to the earlier 12:30-vs-11:30 incident

Not established from here. The proactive transitions log contains exactly **one**
clock claim across all 66 rows — this one — so the earlier incident happened on a
different path and its mechanism cannot be compared from this organ's record. If it
occurred on a path carrying `format_snapshot`, it is a different defect (a clock that
was present and wrong) from this one (a clock that was absent).

## Scope

This is not runtime-presence continuity. That organ answers *was I alive across this
interval*, and answers it correctly. This is a different sense: **what time is it
now** — and on the proactive path Maez has no organ for it.

Promoted from "investigate if it repeats" to an open defect, per the owner. No repair
proposed here; the order was trace only.
