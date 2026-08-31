# The trace must obey the aperture doctrine too

Status: **QUEUED — next instrumentation-only repair.** Owner-promoted
2026-08-31 after the dedup episode. Not started. No new autobiographical
store; this is a repair to the EXISTING turn trace.

## Why it stopped being a nicety

Two failures, both mine, both caused by the trace having invisible
boundaries:

1. **Owner-facing output is capped at 500 characters.** Delivered replies
   ran 2,553–3,469 characters. Grading what Maez *concluded* — whether it
   revised its model, whether it caught a contradiction — required
   screenshots on three consecutive turns, because the trace keeps only
   hashes plus a 500-char excerpt and nothing else on disk retains the
   text.

2. **Selected-but-not-executed actions were absent entirely.** The
   planner-pass dedup suppressed every aperture movement after the first,
   and a suppressed attempt never became a tool call. So four live turns
   recorded exactly one `read_file` each, and I read the missing rows as
   Maez choosing to stop. It had attempted 2–4 reads every time. I then
   spent three turns theorising about planner cadence and designed a
   prompt experiment for a defect that lived in a dedup key.

The second is the serious one: **the causal trace omitted a causal
event**, and the omission was indistinguishable from the event not
happening.

## The lesson, which is the episode's own

> A trace with an invisible boundary can make the researcher mistake a
> slice for the world.

This is exactly what `search_files` did to Maez in the same episode
(217 matches rendered as nine documentation paths), and exactly what
`read_file` did (5,000 characters advertised, 1,283 delivered). The
instrument we grade Maez with has the same defect class we have been
repairing in the organs Maez perceives with — and it produced the same
failure mode, in the reviewer instead of the organism.

## What the repair should do

Apply the aperture doctrine to the trace itself:

- **Quantitative truncation.** Where the trace bounds a field, say so
  with counts, the way `bounded()` already does everywhere else.
- **Enough delivered model output to audit a claim.** Sufficient to check
  whether a stated conclusion is grounded in the observations recorded in
  the same row. Not the whole reply for its own sake.
- **Explicit representation of selected-but-not-executed actions.**
  Partially delivered by `30a8034`, which records suppressed attempts as
  typed transcript events. The trace should be able to say, across the
  whole vocabulary: selected by planner / executed / dedup-suppressed /
  authority-refused / pending / error.
- **No new store.** The existing trace row carries this, or it is not
  done.

## Related open item

`trace.error` is empty on failed cognition (carried from the D1 doc). Same
family: the row exists, the field that would explain it does not.
