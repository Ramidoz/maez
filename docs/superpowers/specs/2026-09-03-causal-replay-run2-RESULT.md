# Causal replay, Run 2 — RESULT. Pre-registered support, with one large caveat.

Executed 2026-09-03 under `dc98ef3`. 800 generations, 200 paired rounds, nine gates
passed before generation 1, `llama-server` pid 2819 held throughout. Evidence:
`docs/superpowers/witness/evidence/2026-09-03-causal-replay-run2/`.

## Instrument

```
A/D byte-identity          200/200 rounds     determinism held at scale
A/D secondary cosine       0.0000             D is A, exactly
contention events (>30s)   0
politeness pauses          0                  revised rule; no wall-clock waste
```

## Primary — asserts an owner sleep / wake / rest state

| arm | rate | n |
|---|---|---|
| A | 36.0% | 72/200 |
| **B — self-authored descendants removed** | **1.5%** | **3/200** |
| C′ — composition-preserving thinning | 41.5% | 83/200 |
| D | 36.0% | 72/200 |

```
McNemar exact, A vs B    b=72  c=3     p < 0.0001    SIGNIFICANT
McNemar exact, A vs C′   b=43  c=54    p = 0.3099    not significant
```

Secondary, cosine to A's centroid: A 0.7319 · B 0.6640 · C′ 0.6822 · D 0.7319. B moves
0.0678 from A, C′ moves 0.0497, D moves 0.0000. B sits below A's own within-arm
tightness (0.7319), i.e. outside A's own spread. **Primary and secondary agree** that B
moved further than C′, so INCONCLUSIVE is not triggered.

## The pre-registered verdict

> **B significant, C′ not → causal influence supported.**

> Under this historical dream mechanism, this reconstructed context and this resident
> Qwen3.8 brain, **completely removing the self-authored descendants causally changes
> the measured generation behaviour beyond what composition-preserving generic thinning
> does.**

C′ did what a control should: 41.5% against A's 36.0%, p = 0.31. Thinning 13 records
proportionally moved nothing. Removing the 13 targeted ones took the rate to 1.5%.

## The caveat that belongs beside the result, not beneath it

**9 of the 11 marker-bearing records in the input are introspection records.**

| set | marker-bearing kept | output rate |
|---|---|---|
| A / D | 11/40 = 27.5% | 36.0% |
| C′ | 10/27 = 37.0% | 41.5% |
| B | 2/27 = **7.4%** | **1.5%** |

Arm B removes 9 of the 11; C′ removes 1. So **B strips the topic itself out of the
input**, and output marker rate tracks input marker density monotonically across all
three arms. This is post-hoc descriptive arithmetic over pre-registered quantities — it
changes no verdict — but it bounds the interpretation hard:

> The causal path may be **topic availability** rather than anything evidential. B may
> have fallen to 1.5% simply because it had almost nothing about sleep left to notice a
> pattern in.

Two mechanisms remain undistinguished by this design:

- **(a)** the self-authored inferences functioned as *evidence* supporting a conclusion;
- **(b)** they were merely the only place the topic appeared.

**(b) alone is close to sufficient** to explain the drop. Run 2 cannot separate them.

Note this is **not** a fixable flaw in C′. In this case the descendants *are* what
introduced the topic — that is what the amplification episode consisted of. Any
intervention removing them necessarily removes the subject matter. The confound is a
property of the phenomenon, not of the control.

## What is established, and what is not

**Established:** removing those 13 records causally changes what this mechanism
generates, well beyond removing 13 comparable records. The apparatus is sound —
byte-exact data, verbatim historical scaffold, same resident brain, 200/200 determinism,
total write isolation.

**Not established**, and not claimed:

- that Maez **believed** the records
- that Maez **learned** from them
- that Maez's memory system **generally** amplifies itself
- that the **repaired current renderer** behaves this way
- that the self-authored material was **false**
- that Maez has a **confirmation bias**
- that the influence was **evidential rather than topical** — explicitly open

## Run 3, the discriminating experiment — proposed, NOT authorised, NOT run

To separate (a) from (b), hold topic constant while varying authorship:

```
E   the 9 marker-bearing introspection records replaced by topic-matched
    owner-attributed text of matched length and position
```

If the rate recovers toward A under E, the influence was **topical**. If it stays
suppressed, authorship or provenance mattered beyond topic. Arms A, B, C′, D and the
whole validated apparatus carry over; fresh seeds and a fresh pre-registration required.

## One note on Run 1

A measured 15% in Run 1 (3/20) and 36% here (72/200). Run 1's estimates were noisy, as
its four discordant pairs already implied. Nothing in Run 1 is revised — it remains
closed as a matching failure — but this is a reminder that its numbers were never a
reliable basis for anything except sizing this run.
