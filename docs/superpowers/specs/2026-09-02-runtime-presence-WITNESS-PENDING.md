# Runtime presence continuity — witness PRE-REGISTERED, pending

Organ `62cf904`, read-only door `3878a75`. Activated 2026-09-02.
**Structurally built; the one remaining claim is live continuity across an
actual instance boundary.**

Current instance at pre-registration: `9b525234db8a`, classification
`first_observed_instance` (the honest state after the self-inflicted
corruption was preserved and removed rather than reconstructed).

## Do not manufacture the witness

**Do not reboot to satisfy this.** The next genuine runtime stop → later start
is the witness, whenever it happens for a real reason.

It also **does not need to involve Windows**. Any real stop/start suffices — the
cause of the stop is deliberately outside this organ.

## The twelve checks, fixed before the boundary exists

| # | check |
|---|---|
| 1 | the instance before shutdown has its stable runtime-instance id |
| 2 | graceful case: `mark_clean_shutdown` records the actual end **before** the next instance exists |
| 3 | the next instance gets a **different** id |
| 4 | the organ reports `continuous presence across interval: no` |
| 5 | graceful case: offline interval derived from recorded end → new begin timestamps |
| 6 | unclean case: exact shutdown time stays **unknown**, only a justified bound reported |
| 7 | the model-visible block corresponds to the **persisted state**, not reconstructed logs |
| 8 | planner and synthesis receive the **same** runtime-presence fact |
| 9 | present `healthy` state stays separate from historical presence |
| 10 | owner-gap rhythm (`completed_gap_rhythm_context`) remains independent |
| 11 | **no inferred cause** — no "Windows", no reason — unless dialogue supplies it |
| 12 | **no lifecycle state is mutated by the witness/inspection process itself** |

Check 12 is not ceremonial. It is the exact failure of 2026-09-02, and grading
must be done through `inspect_state()`.

## Closure, if it passes

> **Runtime presence continuity — LIVE CLOSED.**
> Maez can distinguish an interval it inhabited from an interval during which its
> runtime did not exist, without fabricating an exact boundary when the substrate
> cannot know one.

## Then, and only then

**Stage-2 proactive characterization Epoch 2, from zero.** The five aborted
Epoch-1 attempts are **not pooled** and are not read.

## The principle from today

> **A process cannot observe its own lifecycle by pretending to enter it.
> Read-only proprioception needs a read-only door.**

## Standing order

Use Maez normally. Stage 2 waits. Support-gate Attempt 2 and C0 continue
independently; formation stays off; C1 stays undesigned; judge latency stays
queued; dream lineage stays stopped.
