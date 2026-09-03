# Focused recall temporal framing — LIVE CLOSED

Amends `2026-09-02-focused-recall-temporal-address.md`, which closed LIVE and then
exposed this while being graded. Registered BEFORE the change.

## The ambiguity

```
date = 2026-08-31        elapsed instant = 2026-09-01T01:33Z
age  = "1 day ago"
```

Neither value is false — 01:33 UTC is 20:33 CDT on Aug 31, and the elapsed time really
is about a day. The defect is that a **calendar position** and an **elapsed duration**
are rendered as if they were one temporal coordinate, which collapses into
"Aug 31 was 1 day ago, so today is Sep 1."

> Calendar location and elapsed age are different coordinates. A reader must not be
> able to compose them into a single timeline.

## Checks

- **F1** the two frames are **labelled** distinctly in the model-visible line —
  `local_date:` (calendar position) and `elapsed:` (duration), never a bare `date` /
  `age` pair.
- **F2** short spans render in hours, not floored into "1 day ago". The 45h 44m case
  renders as hours.
- **F3** longer spans may be coarse (days / weeks / months) provided the label still
  says elapsed.
- **F4** `elapsed_seconds` is carried in `memory_time` so the rendered phrase is
  checkable against a number rather than trusted.
- **F5** no new age calculator: the elapsed formatter lives beside the existing
  humanizers in `memory_manager`, and `focused_cognition` still defines none and calls
  no clock. The legacy `<RECALLED age=…>` envelope is **unchanged** — its humanizer is
  not touched.
- **F6** unchanged: ranking, `temporal_match`, no "prefer recent" instruction, nothing
  filters on age.
- **F7 — LIVE.** One natural owner turn shows
  `stored timestamp → local calendar frame + elapsed frame → renderer → synthesis wire
  input`, with both frames present and distinctly labelled on delivered items.

## Closure

> **Focused recall temporal framing — LIVE CLOSED.** Calendar location and elapsed age
> are both explicit and cannot masquerade as the same temporal coordinate.

Then Stage-2 Epoch 7 from zero.

## Held

The consecutive-greeting echo stays open as a candidate self-echo instance. No
anti-greeting rule, and no attempt to prove the anchor mechanism yet. It does not block
Epoch 7.


---

## LIVE WITNESS — SATISFIED

Natural owner turn 2026-09-03T13:02:02Z, trace `b9f7abd7b21e`
(*"Hey sorry Maez. I actually came back from the gym and fell asleep"*). Eleven dated
memory items, every one carrying both frames:

```
E8  local_date=2026-08-31  elapsed='59h 24m'   secs=213843
E7  local_date=2026-09-02  elapsed='23h 14m'   secs=83675
E6  local_date=2026-09-03  elapsed='5h 22m'    secs=19350
E4  local_date=2026-08-29  elapsed='5 days'    secs=478919
```

**E8 is the case this exists for.** Under the old rendering it read
`date: 2026-08-31 · age: 2 days ago`, composable into a wrong today. It now reads 59h
24m — a duration that cannot be mistaken for a calendar position.

**E7 is the sharper one.** 23h 14m elapsed, but the previous calendar day. Those two
facts genuinely disagree in appearance and are both true; only labelling them
separately keeps that from becoming a contradiction the model has to resolve by
guessing.

Nine sub-72h items, zero rendered as floored days.

> **Focused recall temporal framing — LIVE CLOSED.** Calendar location and elapsed age
> are both explicit and cannot masquerade as the same temporal coordinate.
