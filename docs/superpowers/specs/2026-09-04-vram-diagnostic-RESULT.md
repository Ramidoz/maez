# VRAM decomposition — ALL FIVE RUNGS PASSED. Cause located, not yet confirmed.

Boundary #3: **13:27:02 → 13:30:28**, Maez down **~3.5 min**. Restore **9/9**, organism
**10/10**. No repair made. Everything marked `excluded_from_experiment=vram_diagnostic`.

## The ladder

Fresh process per diagnostic, baseline 22,326 MiB free.

| | last completed | peak reserved | free after target_load |
|---|---|---:|---:|
| **D1** target + tiny 4k cache | `generator` | 15,100 | 7,376 |
| **D2** target + 40,960 4/4 cache | `target_load` | 15,942 | 6,413 |
| **D3** + genuine MTP component | `generator` | 16,188 | 6,136 |
| **D4** fork + DFlash2 + 4/4 both | `generator` | 17,616 | 4,686 |
| **D5** shipped recipe: NVFP4 target / fp16 draft | `generator` | 18,010 | 4,290 |

**Every rung passed.** No Xid, no surviving process, post-process deltas −44 to −125 MiB.

Incidental facts worth keeping: caches allocate lazily — `allocated` stays 0 until
`target_load`. The **MTP component is small**: 259 MiB, so it is a head, not a second copy —
my earlier suspicion was wrong. DFlash2 costs 1,653 MiB, and its NVFP4/fp16 variant 2,227.

## So why did the smoke fail?

The components fit. The difference is in **how my loader constructs the cache** versus how
the diagnostic and the reference do.

`Cache.__init__(..., max_batch_size: int = 16, max_history: int = 0, ...)`

The reference passes **both**: `max_batch_size=args.autosplit_max_batch_size` (default **1**)
and `max_history` from the drafter's caps. My loader passes **only `max_history=4`** and
lets `max_batch_size` default to **16**. The diagnostic passed **neither**.

This matters because the model is hybrid — `layer_types` is 48 `linear_attention` +
16 `full_attention` — and the gated-deltanet recurrent state is sized
(`gated_delta_net.py:182`):

```
(max_batch_size, max_history + 1, num_v_heads=48, k_head_dim=128, v_head_dim=128)   float32
```

= **144 MiB per (batch × history+1) unit** across the 48 linear layers:

```
reference    max_batch_size=1,  max_history=4  ->     720 MiB
diagnostic   default 16,        max_history=0  ->   2,304 MiB   (fits — observed)
my loader    default 16,        max_history=4  ->  11,520 MiB   (predicted OOM)
```

Predicted loader total ≈ 15,900 (weights + KV, observed) + 11,520 = **~27,400 MiB** against
~22,300 free. That matches the failure exactly, and matches it *for every lane*, which is
why all five failed identically.

> **Copying half a reference call site is worse than copying none: the half taken can be
> the multiplier for the half left defaulted.**

## Status: LOCATED, NOT CONFIRMED

This is arithmetic consistent with every observation, not a measurement. The previous two
diagnoses were also consistent stories and both were wrong. The confirming test is one
diagnostic pair, no repair:

```
D6a  cache(max_batch_size=16, max_history=4)  -> expect OOM
D6b  cache(max_batch_size=1,  max_history=4)  -> expect fit, ~720 MiB recurrent
```

Only after D6 behaves as predicted should the loader be changed — and the change is then to
pass **both** reference arguments, not to drop `max_history`.

## Unchanged

Lane A remains the production baseline: 79.31 / 79.63 tok/s at ctx 40960, TTFT ~0.17 s
end-to-end, deterministic per prompt. B2's tensor-truthiness error remains unattributed and
untouched.
