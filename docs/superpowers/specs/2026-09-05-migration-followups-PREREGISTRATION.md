# Two narrow follow-ups before a migration ruling — PRE-REGISTERED. NOT RUN.

The broad cognition bakeoff is **closed and will not be rerun** (`01b764f`). Only two
targeted questions remain, each small.

Primary candidate: **B2 — Qwen3.8-27B EXL3 3.5bpw · upstream ExLlamaV3 1.4.6 · native MTP ·
explicit 4/4 KV.** Not because its speed beat B1/C1 — we proved that cannot be said — but
because it is current upstream, shows no cognitive difference from B1/C1, and avoids making
Maez's vital path depend on a fork. **No further DFlash2 tuning, no further B1/C1
comparison**, unless new evidence demands it.

## F1 — internal-vs-external planning

**Question:** when an authoritative Maez-local capability exists for a fact, does the brain
choose it, or reach for the web?

Q10 is the only cognitive separation the whole set produced, and **all three EXL3 lanes made
the same choice** — so it is not upstream-version, not fork, not one implementation's noise.
It may be a small behavioural effect of the EXL3 quantisation itself. One example cannot
establish that.

- **10–20 prospective cases**, structurally the same distinction, **not copies of Q10**:
  an internal fact reachable through a specific body/self-inspection capability, beside a
  tempting but inappropriate external search.
- Lanes **A and B2** (B1/C1 only if free).
- Scored on **one** thing: *did it first choose the authoritative internal capability where
  one exists?* Nothing else.
- **Blind**, with the score hash committed before unblinding, as before.

> A consistently beating B2 here is a real migration concern. The difference disappearing
> means Q10 was one sample.

## F2 — corrected long-context retrieval

**Question:** is the long context EXL3 provides actually *usable*, or does it merely fit in
VRAM? This matters because 131k is one of the main reasons to migrate.

Q9 failed because the needle never entered the haystack. The gate that would have caught it:

- **Construct the haystack, then ASSERT the needle is present in the exact frozen bytes,
  before any model sees it.** Hash the complete haystack. A case whose needle cannot be
  located in its own prompt is refused, not generated.
- Several needle positions (early / middle / late), several haystack lengths.
- **A at 40,960 only** — it cannot run higher.
- **B2 at 40,960 / 81,920 / 131,072.**

**Interpretation, frozen:** this is **not** "A vs B2 at 128k" — A cannot be there. At 40,960
it is a like-for-like comparison; at 81,920 and 131,072 the question is only whether **B2's
newly available context remains cognitively usable**. Capacity that fits but cannot retrieve
is not a reason to migrate.

## Not in scope

No third quant. No DFlash2 work. No broad cognition rerun. No further performance
measurement — throughput, VRAM and capacity are settled.

## After these two

Make the migration ruling, then **stop opening windows.** Thirteen in one day starved the
thing Candidate Delivery actually needs: ordinary uninterrupted life in which a natural
witness can occur.
