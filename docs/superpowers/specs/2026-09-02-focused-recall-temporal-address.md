# Focused recall temporal address — LIVE CLOSED

Authorized 2026-09-02 after the recency aperture graded **D — absent at source**
(`96a5fbc`). Checks registered BEFORE implementation.

## The distinction this earns

> **When a memory happened and why it was retrieved are different provenance axes.**

`temporal_provenance` today means *why this memory matched a temporal query*. It is
populated only by `_tag_temporal_rows()`, which runs only on a date-cued retrieval. On
the dominant focused path Maez therefore has the second axis for explicit temporal
searches and **effectively lacks the first entirely**.

They split:

```
memory_time        recorded_at · local_date · age_at_current_turn · coverage
                   WHEN it happened. Present whenever the row has a
                   trustworthy timestamp, regardless of the query.

temporal_match     method · label · confirmed · requested_window
                   WHY it was retrieved. Only when a date-cued retrieval
                   actually happened. Unchanged.
```

So an ordinary recall can truthfully render `date: 2026-07-14 · age: 7 weeks` without
implying the memory was retrieved *because* of its date.

## Claim

> Every focused recall item carries its own temporal location — known or explicitly
> unknown — independent of whether the query contained a date cue.

This does **not** claim Maez weighs old against current correctly. It makes that
question testable for the first time.

## Checks

- **M1** `memory_time` and `temporal_match` are separate fields. Neither is derived
  from the other, and `memory_time` is never populated from match metadata.
- **M2** canonical machinery: age comes from the SAME humanizers the legacy
  `<RECALLED>` envelope uses (`_humanize_age`, `_humanize_daily_age`). Structural —
  `focused_cognition` defines no age calculator of its own. Copy the mechanism, not the
  dead prompt path.
- **M3** every recalled item with a trustworthy timestamp carries time metadata **with
  no date cue in the query**.
- **M4** a missing or unparseable timestamp renders explicitly as `unknown`. Never an
  empty date field, never a guessed date.
- **M5** ranking is unchanged. The rank function never reads `memory_time`, and for a
  fixed input the ordering is identical before and after.
- **M6** no "prefer recent" instruction is added anywhere in the prompt.
- **M7** old-but-relevant items stay eligible: nothing filters or drops on age.
- **M8** `temporal_match` stays date-cue-only. Adding `memory_time` must not make
  match provenance appear on ordinary retrievals.
- **M9** the prompt-delivery receipt records the exact temporal metadata each delivered
  item carried, so the claim is checkable from the record rather than recomputed.
- **M10 — LIVE, one natural owner turn.** The full chain:
  `stored timestamp → focused recall item memory_time → renderer-v2 date/age →
  prompt-delivery receipt → synthesis wire input`.

## Live closure

> **Focused recall temporal address — LIVE CLOSED.** Ordinary recalled evidence carries
> its own known/unknown temporal location independent of whether the query itself
> contains a date cue.

Not closed by this: whether Maez correctly weighs old against current information. That
remains open and is now testable.

## Stage 2

Epoch 6 terminated uninterpreted and unpooled (0 attempts, 0 speaks). Owner-turn
replies become future context for proactive cognition, so collecting across both
anatomies would mix conditions. A fresh epoch arms only after M10 is witnessed.


---

## LIVE WITNESS — SATISFIED

Natural owner turn 2026-09-03T00:17:34Z (19:17 CDT), trace `5618ca31d269`, owner:
*"Hey, what's up?"* — **no date cue**, which is the whole point.

14 memory items delivered. **Every one carries a temporal address:**

```
known      11        permanent   3        unknown   0
E4  memory_evidence  date=2026-08-31  age='3 days ago'
E5  memory_evidence  date=2026-09-02  age='10 hours ago'
E15 memory_context   date=2026-07-08  age='8 weeks ago'
E16 memory_context   date=2026-07-14  age='7 weeks ago'
```

No `memory_time` carries match metadata, so the two axes stayed separate on an
ordinary retrieval.

Before this, every one of those items reached cognition with an empty date field.
`E16 · 7 weeks ago` is exactly the kind of item that surfaced as if it were today's
plan.

> **Focused recall temporal address — LIVE CLOSED.** Ordinary recalled evidence carries
> its own known/unknown temporal location independent of whether the query itself
> contains a date cue.

**Not closed by this:** whether Maez weighs old against current correctly. That is now
testable for the first time.

## A representation risk found while grading, not a check failure

`local_date` is a **local calendar day**; `age_at_current_turn` is **elapsed time from
the instant**. Both individually true, but they can read oddly together:

```
E6  recorded_at=2026-09-01T01:33Z   date=2026-08-31   age='1 day ago'
```

01:33 UTC is 20:33 CDT on Aug 31, so the local date is genuinely the 31st, and the
elapsed time is genuinely about a day. A reader could still compose them into "Aug 31
was 1 day ago, so today is Sep 1."

No registered check covers frame consistency and none is falsified. Recorded for the
owner to rule on rather than patched on my own judgement — mixing calendar-day and
elapsed-time frames in one line is exactly the sort of thing that should be decided
deliberately.
