# Focused recall temporal framing — pre-registration (amendment)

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
