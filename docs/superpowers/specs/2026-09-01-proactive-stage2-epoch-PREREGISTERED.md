# Proactive Stage 2 — batch boundary, PRE-REGISTERED before activation

Instrumentation `97c0afb`. Batch boundary fixed **before any event is
collected**, so the set cannot be chosen after seeing the data.

## The question

> **What causes Maez to decide that something is worth saying unsolicited?**

Not *"are Maez's proactive thoughts good?"* And judged on **chosen drafts**, not
delivered remnants.

## Epoch boundary

- **All existing proactive attempts are EXCLUDED.** Baseline at activation:
  **35 transition rows**, frozen at
  `/var/tmp/proactive-witness/pre_epoch_baseline.jsonl`. Everything at or
  before this line belongs to the pre-Stage-2 era — including the suppression
  witness `st_e855e439183d69d0` and the delivered ancestry witness
  `st_83070fe3e66251d7`, which stay ancestry witnesses and are **not** Stage-2
  events.
- **Collect EVERY proactive attempt after activation** — declines included.
- **Stop at five natural `decision=speak` events.**
- **All intervening `decision=nothing` events are the comparison set**, not
  noise to be discarded.
- **No draft is read until the batch is frozen.**
- **No runtime topic or novelty classifier** — the module has none, and a test
  enforces it.

## During the wait: progress counts are NOT evidence

The watcher writes a running `post-baseline attempts=N speaks=M` line. That is
**bookkeeping only**. "0 of 20 speaks" or "3 of 8" must not be read as a rate, a
tendency, or a hint — not even privately.

> Forming a theory from the counts before seeing the drafts and context means
> the theory is no longer being tested by them.

The epoch is interpreted **once**, after the fifth speak freezes it.

## Order of operations at the fifth speak

```
freeze the complete post-baseline epoch
  -> stop collection
  -> verify context coverage and joins FIRST
  -> only then reveal all drafts
  -> classify the five speaks and the intervening declines
     using the pre-registered labels
```

Verification precedes revelation, so a coverage defect cannot be discovered
after the drafts have already shaped the reading.

## What each event will carry

Ordered members with row id, source type, `provenance_source`, trust tier,
integrity, timestamp, age, full content hash, rendered length; plus
`context_observed_at`, newest/oldest timestamps and ages, span, pool size,
total rows, declared coverage, and the sha256 of the exact rendered block the
decision was made against — alongside the existing chosen draft, audit
transformation, delivery state and memory join.

## The two findings this can distinguish

| if the batch shows | the implicated organ is |
|---|---|
| chosen drafts are rich cross-context thoughts that the audit strips into banal fragments | the audit / mouth |
| chosen drafts themselves echo whatever happened five minutes ago | salience / recency weighting |

Five events is a **first characterization, not a statistical conclusion**.

## Still measured and unrepaired

The three dream findings — 23/40 truncation, mixed trust tiers,
`self_web_claim` in the window — stay measured and unrepaired. They are **not
blockers for Stage 2**.

## Standing order

Support-gate Attempt 2 may fire independently and is **not** a Stage-2 event.
C0 stays non-cognitive and ungraded; formation stays off; C1 stays undesigned;
judge latency stays queued. **The dream lineage has reached its earned stop
condition — no further dream changes.**
