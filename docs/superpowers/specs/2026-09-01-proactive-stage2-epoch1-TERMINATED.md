> **EPOCH 1 TERMINATED 2026-09-01, incomplete.**
>
> Reason: a live runtime-continuity defect required a **model-visible** substrate
> repair. Adding proprioceptive evidence changes the anatomy the proactive mouth
> is being characterized under, and one batch must not span two anatomies.
>
> State at termination, **uninterpreted**: 5 post-baseline attempts, 0
> `decision=speak`. These counts are **not** a finding, not a rate, and are not
> pooled with any future epoch. Nothing was read.
>
> A fresh epoch begins only after runtime-presence continuity is built,
> activated, and its own witness obtained.
>
> **Experimental cleanliness does not justify knowingly leaving false causal
> anatomy live.**

# Proactive Stage 2 — epoch 1 TERMINATED before completion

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

## Runtime interruption — 2026-09-01 18:44, NOT a new epoch

The host rebooted. Verified post-reboot before anything resumed:

| check | result |
|---|---|
| `maez.service` | active, pid 3363, started 18:44:26 CDT |
| inference servers | 8080 and 8081 both `{"status":"ok"}` |
| resident brain | `Runtime brain confirmed: qwen36-27b via llama.cpp (8080)` — **byte-identical to the pre-reboot line of 2026-08-31 17:35:39** |
| formation | `False` |
| C0 aperture | `True` |
| Stage-2 instrumentation | `True` |
| Attempt-2 repair loaded | `ed750ab` is an ancestor of HEAD `c37e0ee`, tree clean, `project_span` present |
| ledger | **0 bytes** |
| dreams | `applied 11 / rejected 24` unchanged; pending 97 → 99 by natural growth only |

**The baseline stays at 35.** The instrumentation and configuration came back
byte-equivalent with the same Stage-2 code loaded, so this is a runtime
interruption *inside* the same epoch, not a new one. Pre-reboot post-baseline
events are counted once and not re-counted. Post-baseline rows were confirmed to
carry the full aperture (20 members, `coverage_complete=true`).

> **A runtime interruption is not an experimental boundary when the anatomy that
> came back is the same anatomy that left.**

One label discrepancy, recorded and **pre-existing, not a reboot artifact**: the
server on 8080 reports `qwen38-27b` and loads `Qwen3.8-27B-UD-Q4_K_XL.gguf`,
`config/.env` says `qwen36-35b-sft`, and the daemon logs `qwen36-27b`. All three
names predate the reboot and are unchanged by it. It matters only because
receipts elsewhere record `nominator_identity: qwen36-27b`, so a later reader
should not assume that string names the file on disk.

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
