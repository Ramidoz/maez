# Five-lane generation smoke — ALL FIVE PASSED, but not under the frozen sampling

Boundary #6: **14:00:52 → 14:04:16**, Maez down **~3.5 min**. Restore **9/9**, organism
**10/10**. No repair during the window. `excluded_from_experiment=loader_smoke`.

## Every lane loaded, generated and unloaded

| lane | load | drafter | batch/history | target cache | draft cache | tokens | peak VRAM |
|---|---:|---|---|---|---|---:|---:|
| **B1** | 3.1 s | mtp / 4 | 1 / 4 | quant 4/4 | quant 4/4 | 123 | 14,077 |
| **B2** | 3.2 s | mtp / 4 | 1 / 4 | quant 4/4 | quant 4/4 | 123 | 13,974 |
| **C1** | 3.1 s | mtp / 4 | 1 / 4 | quant 4/4 | quant 4/4 | 123 | 14,074 |
| **C2** | 3.2 s | dflash2 / 7 | 1 / 7 | quant 4/4 | quant 4/4 | 120 | 15,937 |
| **C3** | 3.4 s | dflash2 / 7 | 1 / 7 | **nvfp4** | **fp16** | 120 | 16,219 |

No Xid, no surviving lane process, VRAM deltas **−2 to +44 MiB**. Cache classes and bit
widths match each lane definition exactly; drafters report their own depths (MTP 4,
DFlash2 7) and both caches of a lane carry that lane's depth.

**The integration stack is proven**: real weights, real drafter, real tensor token IDs,
real generated tokens, clean unload, on the actual 4090.

## But the generations were NOT the protocol's generations

The frozen protocol specifies **temperature 0, greedy, deterministic**. These runs used the
**library default sampler**. Three direct source observations:

1. `Sampler` is **not exported** from `exllamav3/__init__.py`.
2. So `getattr(self.api, "Sampler", None)` → `None`, and the backend's
   `**({"sampler": greedy()} if greedy else {})` silently passed **no sampler**.
3. `Job` does accept `sampler=` and `seed=`; the real class is `GreedySampler`
   (`= ArgmaxSampler`) in `exllamav3.generator.sampler`.

Consistent with that, the three MTP lanes emitted degenerate repetition —
`"In one sentence, what is a hash join?\n\nIn one sentence, what is "` — running to the
128-token cap, while the DFlash2 lanes produced coherent text. **Determinism was never
exercised**, and the smoke's `generated=True` check only tested for non-empty output, so it
could not see this.

Per-lane `gen_s`/`ttft_s` from this run are **not** performance data: n=1, no warmup, and
now known to be un-gated sampling. B2's 0.78 s against B1's 5.03 s on identical settings is
not a version finding.

## Fourth instance of the same class — and the sharpest

The fake `_Api` exposes `Sampler.Greedy`, **an API surface the real library does not have**.
So in tests the `getattr` guard took the greedy branch, and in production it took the
silent-omission branch. The mock did not merely permit the bug — **it made the wrong branch
unreachable in tests.**

> **A conditional that silently omits a protocol-mandated argument when a lookup fails is a
> default in disguise. If the mock supplies the lookup, the omission branch is never tested.**

## Proposed repair — NOT APPLIED

```python
from exllamav3.generator.sampler import GreedySampler   # explicit, no getattr
job = Job(input_ids=ids, max_new_tokens=n, seed=seed, sampler=GreedySampler())
```

with: a hard failure if the sampler cannot be imported (never a silent omission); the fake
mirroring the real export surface so the omission branch is reachable; a test asserting a
sampler is **always** passed; and determinism re-checked per prompt.

**Confirming observation before trusting it:** one lane, two identical seeds, byte-identical
output — and the MTP degeneracy should disappear if default sampling was its cause.

## Unchanged

Lane A production baseline: 79.31 / 79.63 tok/s at ctx 40960, TTFT ~0.17 s end-to-end.
B2's earlier tensor error is formally withdrawn as a harness bug; **no evidence of any
upstream 1.4.6 incompatibility**.
