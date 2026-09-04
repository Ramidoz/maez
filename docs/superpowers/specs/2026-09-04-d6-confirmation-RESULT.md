# D6 — diagnosis CONFIRMED. `max_batch_size` is the cause.

Boundary #4: **13:39:36 → 13:42:21**, Maez down **~2.5 min**. Restore **9/9**, organism
**10/10**. No repair made. `excluded_from_experiment=vram_diagnostic`.

B1 only, fresh process per arm, identical to the passing D3 configuration
(target + 40,960 quant 4/4 cache + genuine MTP component + its cache), with exactly one
variable changed and `max_history=4` in both.

## Result

| arm | `max_batch_size` | outcome | last completed | peak reserved | free at end |
|---|---:|---|---|---:|---:|
| **D6a** | **16** | **FAIL** `Insufficient VRAM in split…` | `mtp_load` | **21,116** | 1,638 |
| **D6b** | **1** | **PASS** through `generator` | `generator` | **14,288** | 8,080 |

Against the frozen decision rule — *D6a OOM + D6b fits ⇒ CONFIRMED* — the diagnosis is
**CONFIRMED**.

The single argument moves peak reserved by **6,828 MiB**, and D6a dies inside `target_load`
after `mtp_load` completed, exactly where an OOM would fall.

## Magnitude: right mechanism, wrong arithmetic

My predicted delta was 11,520 − 720 = **10,800 MiB**. Observed: **6,828 MiB**.

So the causal claim is confirmed but **my sizing formula is not**. Treating
`(max_batch_size, max_history+1, 48, 128, 128)` float32 across all 48 linear layers as the
whole story overestimates by ~4 GB — the conv-state tensor, dtype packing, or the set of
layers that actually allocate the full shape must differ from what I assumed. Recorded so
the number is not reused as though it were measured.

## The cause, stated precisely

`Cache.__init__(..., max_batch_size: int = 16, max_history: int = 0, ...)`

The loader passed **`max_history=4` and let `max_batch_size` default to 16**. The reference
passes **both**. Because the recurrent state of the 48 `linear_attention` layers scales with
the product of the two, setting one while inheriting the other multiplied the allocation.

> **A default is still an input. When two dimensions multiply, explicitly setting one while
> silently accepting the other can be worse than leaving both untouched.**

This is why the diagnostic (which passed *neither*, getting 16×1) fit while the loader
(16×5) did not, and why every lane failed identically.

## The repair, specified but NOT YET MADE

Not "set history to 0". Reproduce the reference contract in full:

```
max_batch_size = 1                                   # the reference's autosplit value
max_history    = drafter.caps["default_draft_size"]  # per lane's ACTUAL drafter
```

so MTP and DFlash2 each get their own legitimate history rather than a hardcoded 4. The
hostile mock then enforces **both** arguments, described as protecting a **measured**
cache-construction contract.

After the repair: **one loader-smoke micro-window across B1/B2/C1/C2/C3**. The D1–D5
decomposition does not need repeating.

## Unchanged

Lane A production baseline: 79.31 / 79.63 tok/s at ctx 40960, TTFT ~0.17 s end-to-end,
deterministic per prompt. B2's tensor-truthiness error remains unattributed.
