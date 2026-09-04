# EXL3 performance bakeoff — RESULT. Migration NOT authorized.

Window #11, **14:52 → 15:33 (41 min)**. Restore **9/9**, organism **10/10**. Protocol
`97b83e1`, harness `bd3b5c5` / `3132b4e0…`. 32 cells, no aborts, no tuning after the
boundary opened.

## Raw

```
lane      ctx  cells    decode tok/s (both limits)   median   peak VRAM
A       40960    4   79.3 / 79.6 / 76.0 / 76.1        77.7    21,663 MiB
B1      40960    2            101.1 / 105.8          103.4    16,198
B1      81920    2             99.4 / 102.8          101.1    16,933
B1     131072    2              89.8 / 94.6           92.2    18,506
B2      40960    2             96.0 / 102.9           99.4    16,317
B2      81920    2            102.6 / 100.1          101.3    16,944
B2     131072    2            102.8 / 103.7          103.3    18,183
C1      40960    2             99.6 / 105.9          102.7    16,339
C1      81920    2             91.7 / 105.0           98.3    17,017
C1     131072    2            100.5 / 101.2          100.9    18,120
D7a     40960    2             93.2 / 105.7           99.4    18,659
D7a     81920    2              95.8 / 99.3           97.6    19,973
D7a    131072    —   CEILING: would not load
C3      40960    2             99.6 / 104.6          102.1    18,471
C3      81920    2            106.7 /  78.4           92.6    19,601
C3     131072    —   CEILING: would not load
```

## SUPPORTED

**EXL3 is materially the better 4090 serving stack.** At 40,960: production **~78 tok/s at
~21.7 GB**; EXL3/MTP lanes **~99–103 tok/s at ~16.2–16.3 GB**. Roughly **+25–33% throughput
while freeing ~5 GB**.

**Context capacity is arguably the bigger result.** B1/B2/C1 ran **131,072 tokens at
~18.1–18.5 GB** — more than **3× production's pinned 40,960**, still below production's
current footprint. This states *what the EXL3 stack enables*; A exists only at 40,960, so it
is not a controlled context comparison.

**Two measured ceilings.** D7a and C3 would not load at 131,072; their 81,920 cells already
sit at 19.6–20.0 GB. The DFlash2 drafter's weights plus its cache is the difference.
**Measured ceiling, not failure.**

## NOT SUPPORTED

**No reliable speed ranking among B1/B2/C1/D7a/C3.** Four Lane-A cells under identical
frozen conditions spanned **76.0–79.6 tok/s, a 4.7% spread** — *observed production
run-to-run variability*, **not** a characterized noise floor; four cells cannot describe the
distribution, only warn against over-reading 2–4% gaps.

Against it, every frozen contrast is **unresolved**:

```
B1 <-> C1   fork            103.4 vs 102.7   within variability
B1 <-> B2   version         103.4 vs  99.4 at 40k, 92.2 vs 103.3 at 128k — sign inconsistent
C1 <-> D7a  MTP vs DFlash2  102.7 vs  99.4   within variability
D7a <-> C3  target KV        99.4 vs 102.1   within variability
```

Within-cell spread exceeds between-lane spread: **C3 at 81,920 gave 106.7 and 78.4 for
identical work** (27%); C1 at 81,920 gave 91.7 and 105.0. The 128/512 axis is
**non-discriminating** — prompts terminate naturally near 38–111 tokens — so those pairs are
repeat measurements, which is exactly why the variability is visible.

## Standing judgements

**DFlash2 has not earned its complexity.** No demonstrated speed advantage over MTP, more
VRAM, no 131k, substantially more integration cost, and one cache configuration outright
nondeterministic (C2, disqualified). Status: **interesting accelerator / future revisit**,
not a candidate resident configuration. Evidence preserved; no further tuning.

**No reason to put Maez's brain path on a fork.** B1 and C1 are indistinguishable on
performance and produced byte-identical output in the determinism gate. If upstream gives
the same behaviour, upstream is the correct place for a vital path.

**Deployment candidates carried forward: B2 (current upstream 1.4.6) and B1 (1.4.2 control).**
B2's 128k figure is interesting, not a speed win.

> **EXL3 performance upgrade — DEMONSTRATED.**
> **Production migration NOT YET AUTHORIZED; cognitive equivalence/superiority untested.**
