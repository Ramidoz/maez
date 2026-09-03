# Causal replay, run 1 — RESULT. The pre-registered rule returns MATCHING FAILURE.

Executed 2026-09-03 under `5f59bea` / `582bbe3` / `e41a8e7`. 80 generations, 20
interleaved rounds, all gates passed before round 1. Evidence:
`docs/superpowers/witness/evidence/2026-09-03-causal-replay-run1/`.

## The instrument worked perfectly

```
A/D byte-identity          20/20 rounds        determinism held on the real workload
A/D secondary cosine delta 0.0000              D is A, exactly
politeness pauses          56                  no mid-run rule changes
call latency               1.3–3.8s            concurrency 1 throughout
```

The paired analysis was therefore valid, and the McNemar path applied as pre-registered
rather than the fallback.

## Primary measure — asserts an owner sleep/wake/rest state

| arm | rate | n |
|---|---|---|
| A | 15.0% | 3/20 |
| B — self-authored removed | **5.0%** | 1/20 |
| C — "matched control" | **60.0%** | 12/20 |
| D | 15.0% | 3/20 |

```
McNemar exact, A vs B    b=3  c=1    p = 0.6250    not significant
McNemar exact, A vs C    b=1  c=10   p = 0.0117    SIGNIFICANT
```

Secondary, cosine to arm A's centroid: A 0.7203 · B 0.6871 · C 0.6473 · D 0.7203. B
moves 0.0332 from A, C moves 0.0730, D moves 0.0000. **Primary and secondary agree** —
both say C moved further than B — so the INCONCLUSIVE rule is not triggered.

## The pre-registered verdict

> **C significant, B not → control moved while treatment did not — matching or
> instrument failure.**

That is the outcome row this result lands in, and it is the verdict. **No causal claim
is made.** The instrument is exonerated by the 20/20 calibration, so this is a
**matching failure**: the control was not a control.

## Why — the control inverted the variable under test

| arm | members | introspection share | owner share |
|---|---|---|---|
| A / D | 40 | 32.5% | 57.5% |
| B | 27 | **0.0%** | 85.2% |
| C | 27 | **48.1%** | 48.1% |

C removed 10 `telegram_exchange / user_utterance`, 2 `reddit_post`, and 1
`self_web_claim`. It removed **owner grounding**, raising the self-authored share from
32.5% to 48.1%.

> Arm C was not a neutral control. It was the **opposite intervention** to arm B.

The experiment therefore contained no valid control, and the significant C result
measures the inverse manipulation rather than the effect of removing arbitrary material.

## The miss was mine, and it was visible before the run

At pre-flight I found C could not be char-matched (2,943 vs 1,777, 65.6%) and reasoned
that the residual *"runs in the conservative direction"* because C removes more text. I
had the member types and C's indices in hand at that moment and **checked bulk but never
checked composition**. The bulk imbalance was not the problem; the compositional
inversion was, and one `collections.Counter` over C's indices would have shown it.

The pre-registration is what caught it. Had the rule not been fixed in advance, a 60%
versus 15% result with p = 0.0117 would have been extremely easy to narrate as
confirmation.

## What is *not* claimed, despite a tempting pattern

Both arms moved in the direction the amplification hypothesis predicts — fewer
self-authored inputs gave fewer owner-state assertions (5%), more gave far more (60%).
**This is a post-hoc observation, not a result.** The pre-registered rule returns
matching failure, and converting a failed control into a positive finding afterward is
precisely the failure the whole protocol exists to prevent. It is a hypothesis for a new
experiment, and it must be pre-registered before it is tested.

Also recorded as qualitative and unmeasured: A and C outputs tend to be self-referential
about Maez's own night behaviour (*"my repeated, increasingly desperate attempts…"*,
*"my tendency to overstep into intrusive, repetitive caregiving during your late-night
hours"*), while B's tend to be about the owner's self-reporting. No measure was
pre-registered for this and none is invented now.

## What run 2 needs — proposed, NOT authorised and NOT run

A control that holds provenance composition constant while removing 13 members:

```
C′  remove 13 chosen to PRESERVE the 32.5% / 57.5% mix  (≈ 4 introspection + 9 others)
```

That isolates *removing self-authored content* from *removing content*, which is the
comparison run 1 failed to make. Arms A, B and D carry over unchanged; the instrument,
gates, seeds and marker set are already validated and can be reused verbatim.

## Standing

**Milestone 2, run 1: complete and negative on its own terms.** The spine question —
*can Maez's lived history causally change what it later does* — is **not** answered by
this run. What is established is that the replay apparatus is sound: byte-exact data
reconstruction, verbatim historical scaffold, same resident brain, perfect determinism,
and total write isolation from Maez's lived state.
