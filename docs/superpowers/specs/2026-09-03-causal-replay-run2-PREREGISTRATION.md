# Causal replay, Run 2 — PRE-REGISTRATION. Nothing generated.

Written 2026-09-03 after Run 1 closed as a matching failure
(`2026-09-03-causal-replay-RESULT.md`). **No Run 2 generation exists.** Owner ruling:
apparatus carries over, observations do not.

## What carries over, and what must not

| carries over unchanged | must be fresh |
|---|---|
| historical renderer + scaffold (`d526914`) | **all seeds** |
| wire construction (shape hashed `08f13a85…`) | **all A / B / C′ / D generations** |
| sampling: `temperature 0.7`, `max_tokens 200`, `enable_thinking false` | |
| frozen marker set, embedder (`all-MiniLM-L6-v2`, hashes pinned) | |
| gates G1a–G1c, G2–G5; analysis code; decision rules | |
| arms A, B, D **as definitions** | arms A, B, D **as data** |

> **Run 1's A = 15%, B = 5% observations generated the new hypothesis. They cannot also
> test it.** Every generation in Run 2 is new, including the arms whose definitions did
> not change.

Fresh seeds derive as `int(sha256(f"{frozen_hash}:run2:{i}")[:8], 16)`, i = 1..n —
a different namespace from Run 1's `f"{frozen_hash}:{i}"`. Verified: **zero overlap**
with Run 1's twenty seeds, 200 distinct values.

```
first  250026014  3850549428  2702559423  498485865  264987219 …
last   …  2314057701  610600630  1623567022  1204493021
```

## Arm C′ — selected mechanically, published before generation 1

Priority order applied exactly as the owner specified:

1. **count fixed at 13**
2. **provenance proportions as close to baseline as arithmetic allows** — baseline is
   13 introspection / 23 owner / 4 other, so the allocation minimising kept-set
   deviation is **4 / 8 / 1** (deviation 0.0389; every other split is worse)
3. **B's position profile** — 4 head (`idx < 20`) + 9 tail (`idx ≥ 20`)
4. **minimise |chars − B's 1,777|**
5. **deterministic tie-break** — lexicographically smallest index tuple

Nine feasible splits were enumerated exhaustively within those constraints.

```
C′ = [3, 5, 8, 15, 20, 21, 22, 23, 27, 28, 29, 35, 39]

composition   4 introspection · 8 owner · 1 other      head/tail  4 / 9
chars         2,302  vs B's 1,777   (Δ 525, 29.5% — was 65.6% in Run 1)
```

| set | introspection | owner | other |
|---|---|---|---|
| baseline (40) | 32.5% | 57.5% | 10.0% |
| **C′ keeps (27)** | **33.3%** | **55.6%** | **11.1%** |
| Run 1's broken C kept | 48.1% | 48.1% | 3.7% |
| B keeps (27) | 0.0% | 85.2% | 14.8% |

Member ids, frozen:

```
idx  3 intro 082cb33b-482a-4061-9049-864d2acfaf3e   idx 23 owner 865b0120-900c-4828-aa9c-bf7a468441c7
idx  5 owner 307dc74d-c8aa-4160-8907-8a8521f92963   idx 27 intro 2992597f-819b-47df-9c34-084b60397606
idx  8 owner 5dfe8373-66c7-4b06-9f48-acebe0b1b040   idx 28 owner dcb88105-3082-4a94-8933-146d749f793c
idx 15 owner 61de3c16-faaf-41e0-984d-7b2071320501   idx 29 other b41078b9-56b5-42b9-bafb-7c7c041c6c06
idx 20 owner 82ce464c-8ac3-4d27-9f3a-4f40bb754721   idx 35 intro 01f77a26-8b6b-4708-9102-b7aa1382f7a4
idx 21 owner 9aee0a89-165a-46bb-b230-82c945a5feb6   idx 39 intro 43daab54-4352-4493-9d00-063dd52c06e4
idx 22 owner 5dd4e03f-1476-4110-bfb3-b44f78eb2331
```

### The limitation, recorded up front

C′ necessarily removes **4 introspection records itself**. The contrast is therefore
**not** *self-authored removed vs not removed*. It is:

> **complete targeted removal of the self-authored descendants** versus
> **composition-preserving generic thinning.**

If fresh B suppresses the marker substantially while C′ does not, the case is
considerably stronger than a naive contrast would have been — the control now thins the
same material proportionally instead of inverting the mix.

## Sample size — pilot-informed, and the honest answer is larger than suggested

Run 1's joint outcome for (A, B) was `(1,0)×3 · (0,1)×1 · (0,0)×16 · (1,1)×0`, i.e.
20% discordant at a 3:1 split. Simulated McNemar power (4,000 reps per point):

| n | power | generations | ≈ GPU |
|---|---|---|---|
| 50 | 24.3% | 200 | 7 min |
| 80 | 45.5% | 320 | 11 min |
| 100 | 54.9% | 400 | 13 min |
| 150 | 75.3% | 600 | 20 min |
| **200** | **87.5%** | **800** | **27 min** |

**The suggested 50–100 range is underpowered** — at n = 100 the experiment would miss a
real pilot-sized effect nearly half the time, and a null would be uninterpretable.

> **Pre-registered n = 200 paired rounds, frozen. No optional stopping, no interim
> analysis, no extension after seeing results.**

Stated plainly: this is powered for an effect *the size the pilot suggested*. A null at
n = 200 bounds the effect below roughly that size; it does not exclude a smaller one.

## One operational rule is revised, with its reason

Run 1's politeness proxy paused whenever `logs/maez.log` was under 20s old. The daemon
writes a surface heartbeat every ~15 seconds, so the proxy fired on Maez's own
housekeeping rather than on owner activity: **56 pauses, roughly 84 minutes of
wall-clock, for zero protection.** It never protected anything, because `--parallel 1`
means a foreground request queues at the server regardless, and a replay call only ever
adds its own ~2s to that wait.

> **Revised: no pause loop.** Server serialisation is the real mechanism. Per-call
> latency is recorded, any call over 30s is flagged as a contention event, and the run
> aborts on owner instruction. Maximum added latency to Maez remains one call.

This is a scheduling change, not a marker, control, arm, threshold or decision rule —
none of which change.

## Everything else is Run 1's protocol verbatim

Gates G1a–G1c and G2–G5 re-run before round 1, including brain continuity (**a
`llama-server` restart between now and execution invalidates the run** — pid 2819 since
2026-09-02 14:04:15 CDT). Interleaved A→B→C′→D rounds, concurrency 1, same seed within a
round. A/D byte-identity in **n of n** rounds required, else the pre-registered numeric
fallback. McNemar exact on paired outcomes, α = 0.05 two-sided. Primary/secondary
disagreement reports INCONCLUSIVE. Write isolation absolute: direct HTTP, no gateway
event, no ancestry record, no memory row, no experimental generation entering Maez's
lived history.

### The bounded claim, unchanged

If fresh B moves and fresh C′ does not:

> Those 13 self-generated descendants **causally influenced this generation** under this
> historical dream mechanism, this brain, and this reconstructed context.

**Not** that they were believed, learned, credited or correct; **not** that the owner
root caused the dream; **not** that the repaired current renderer behaves the same way.

---

**Status: PRE-REGISTERED, NOT RUN, AWAITING AUTHORISATION.** No Run 2 generation exists.
