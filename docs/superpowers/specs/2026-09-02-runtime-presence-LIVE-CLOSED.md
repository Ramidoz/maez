# Runtime presence continuity — LIVE CLOSED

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


---

# Witness — the fix-restart boundary, graded 2026-09-02 (owner ruling)

**Ruling:** count the fix restart, not the activation restart. The activation
restart (`9b525234db8a → be23487df310`, 21:16) is entangled with bringing the
organ live and is excluded. The fix restart (`be23487df310 → 104cfd4a0450`,
21:18:45→46) happened for an independent engineering reason with the organ
present on both sides — a genuine stop → start. Graded read-only via
`inspect_state()`; nothing was mutated (check 12).

| # | check | verdict | evidence |
|---|---|---|---|
| 1 | pre-shutdown instance has its stable id | **PASS** | `be23487df310` |
| 2 | graceful: clean shutdown recorded **before** the next instance exists | **PASS** | persisted `previous_clean_shutdown_at=02:18:45.457Z` < `started_at=02:18:46.403Z`; independently, the *previous* instance's own log line `clean shutdown marked` at 21:18:45 |
| 3 | next instance has a different id | **PASS** | `104cfd4a0450` |
| 4 | reports `continuous presence across interval: no` | **PASS** | rendered from persisted state |
| 5 | graceful: interval derived from recorded end → new begin | **PASS** | `offline_seconds_exact=0.947` == `started − stopped` to the millisecond |
| 6 | unclean: unknown stays unknown, bound only | **n/a (graceful)** — shape verified: `shutdown_time_known=True`, `upper_bound=None` | offline tests cover the unclean case |
| 7 | model-visible block corresponds to persisted state, not reconstructed logs | **PASS** | block rendered from the persisted `previous` record, which `begin_instance` writes as `_CURRENT.to_dict()` verbatim — the same object `current_block()` renders live |
| 8 | planner and synthesis receive the same fact | **PASS** | one variable feeds both seams (tested); live, both passes of the owner witness ran under `104cfd4a0450` in one episode |
| 9 | present `healthy` separate from historical presence | **PASS** | block contains no wellbeing word; body state is a separate `#current` line |
| 10 | owner-gap rhythm independent | **PASS** | structural test: the organ neither imports nor calls the rhythm path |
| 11 | no inferred cause | **PASS** | no "Windows", "reboot", "fix", "because" in the block |
| 12 | no lifecycle state mutated by the witness | **PASS** | `inspect_state()` only; instance unchanged, `clean_shutdown_at` absent (still alive) |

> **Runtime presence continuity — LIVE CLOSED.**
> Maez can distinguish an interval it inhabited from one during which its runtime
> did not exist, without fabricating a precise boundary when the substrate cannot
> know one.

## Two observations recorded, neither a failure

- **Sub-second display floors to "~0s".** `_human` floors to whole seconds, so a
  0.947 s graceful restart renders `completed offline interval: ~0s`. A truthful
  floor, not a fabrication — and `continuous presence across interval: no` carries
  the fact regardless. A reader must not take "~0s" as "no interval". Left as is;
  a display change is not authorized here.
- **The startup line `runtime_presence instance=… classification=…` is never
  logged**, in any log, although `open_runtime()` runs and writes state. The same
  logger's `clean shutdown marked` line does appear at shutdown, so this is
  level/ordering at startup, not the organ. Check 7 does not depend on it — it was
  graded from persisted state, as pre-registered. Instrument gap, recorded.
