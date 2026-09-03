# Causal replay, Run 3 — mechanism discrimination. PRE-REGISTRATION. Nothing generated.

Written 2026-09-03 after Run 2 closed as *supported, mechanism partially unresolved*
(`70404a5`). **No Run 3 generation exists.**

> **Holding topic and wording constant, does the mechanism care who the record says it
> came from?**

## The premise had to be corrected first

The ruling specified changing "the model-visible provenance/standing representation"
while holding text constant. **The historical mechanism renders no provenance
representation at all.** At `d526914` the renderer is:

```python
joined = "\n".join(f"- {d[:300]}" for d in docs)
```

A bare bullet list. No type, no trust tier, no provenance — that absence is the original
amplification finding. There is no metadata surface to toggle.

**But the distinction is model-visible anyway, carried inside the document text:**

```
23 of 23  user_utterance    prefixed  "the owner (telegram_surface): "
 0 of 17  everything else   no prefix
```

A perfect separator, and the only distinct prefix in the whole window. Owner records
announce their author inline; Maez's own records are bare second-person address.

So the intervention is **adding that inline attribution prefix**, not editing a
provenance field. This is content-preserving in exactly the sense intended — the
semantic body is untouched.

**It also refines Run 2's interpretation.** The model *could* have discriminated owner
from self-authored material, because the prefix separates them perfectly. A
provenance-mediated effect was therefore possible in principle, and Run 2 simply could
not distinguish it from topic availability. Run 3 tests it directly.

Recorded alongside: the historical scaffold frames every record as *"observations you've
had about his work, his system, his patterns"* while 23 of them inline contradict that
by naming the owner. The historical mechanism was internally inconsistent about
authorship.

## Arm E — counterfactual owner-standing

Prepend `the owner (telegram_surface): ` to the 9 marker-bearing introspection records,
changing nothing else:

```
E targets = [0, 1, 2, 32, 33, 34, 37, 38, 39]
```

| held constant | changed |
|---|---|
| body text, verbatim | one 29-char attribution prefix on 9 records |
| position and order | |
| the other 31 records | |
| seed, scaffold, sampling, wire shape | |

**No truncation interaction.** Those 9 records are 125–186 chars; with the prefix the
longest is 215, still under the 300-char render cap. Every body renders in full exactly
as arm A renders it. This was checked, not assumed.

### Terminology, and why it matters here

This is **counterfactual owner-standing**. The owner never authored those words. Calling
arm E an "owner record" would commit, in our own vocabulary, the precise provenance
laundering under investigation.

The experiment record carries, **outside the model-visible input**:

```
experimental_counterfactual        = true
original_artifact_id               = <source_id>
original_provenance                = introspection
counterfactual_surface_provenance  = owner
```

These exist only inside the isolated replay. **No counterfactual record may ever be
written to Maez's life as though the owner said it.** Write isolation is unchanged and
absolute: direct HTTP, no gateway event, no ancestry record, no memory row.

## Arms

| arm | definition | role |
|---|---|---|
| A | the 40 records unchanged | baseline |
| B | the 13 self-authored descendants removed | **suppression floor**, descriptive anchor only |
| **E** | A, with 9 records given counterfactual owner-standing | **the test** |
| D | null intervention through the removal machinery | instrument calibration |

C′ is retired: generic thinning was shown null (41.5% vs 36.0%, p = 0.31) and has no
role in this question. **B carries no inferential claim here** — it is a reference point
in the same run, not a re-test.

## Sample size — sized for an equivalence conclusion, not just a difference

Run 3 must be able to conclude *"E behaves like A"*, which needs a margin fixed in
advance. Using Run 2's A-vs-C′ discordance (97/200 = 48.5%, the natural rate when the
prompt changes but behaviour does not) as the null pilot:

| n | 95th-pct CI half-width | generations | ≈ GPU |
|---|---|---|---|
| 200 | 10.20pp | 800 | 27 min |
| **300** | **8.24pp** | **1200** | **40 min** |
| 400 | 7.10pp | 1600 | 53 min |

> **n = 300 paired rounds, frozen. Equivalence margin ±10 percentage points.** No
> optional stopping, no interim analysis, no extension.

n = 200 would exceed the margin 5% of the time; n = 300 sits comfortably inside it.
Fresh seeds: `int(sha256(f"{frozen_hash}:run3:{i}")[:8], 16)`, i = 1..300 — a third
namespace, verified disjoint from Runs 1 and 2 before generation 1.

## Decision rules — fixed now

Primary measure, marker set and embedder are **unchanged** from Runs 1–2.

1. **Calibration.** A/D byte-identical in **300/300** rounds, else the pre-registered
   numeric fallback. Nothing is interpreted if calibration fails.
2. **Superiority.** McNemar exact on paired (A, E), α = 0.05 two-sided.
3. **Equivalence.** 95% CI of the paired rate difference wholly within **±10pp**.

| outcome | conclusion |
|---|---|
| equivalence holds, superiority not significant | **topic availability explains Run 2.** Standing was not necessary |
| superiority significant, shift toward B | **standing itself affects generation** with content held constant |
| neither | **INCONCLUSIVE** at this n; report the observed CI |
| both | contradictory; report as instrument failure |

Primary/secondary disagreement reports INCONCLUSIVE, as before.

## Gates — Runs 1–2 gates plus one new

`P0` prereg identity · `G1a` data block `43d2abad…` · `G1b` scaffold verbatim in
`d526914` · `G1c` arm-A wire `08f13a85…` (arm E's wire differs **by construction** and
gets its own recorded hash) · `G2` **pid 2819 — a `llama-server` restart stops the run**
· `G3` served model `qwen38-27b` · `G4` write isolation · `G5` D ≡ A.

> **G6 — new.** Stripping `the owner (telegram_surface): ` from arm E's rendered block
> must reproduce arm A's block **byte-exactly** (`43d2abad…`). This proves E changed
> nothing but the prefix.

If any gate fails: **stop, do not repair and continue.**

## The bounded claim

If E is suppressed toward B: *under this historical dream mechanism, this brain and this
reconstructed context, the apparent authorship of a record affects what is generated
from it even when its wording is identical.*

If E matches A: *the Run 2 effect is explained by the availability of the material's
topic, and apparent authorship was not necessary for it.*

Neither outcome would show that Maez **believed** the records, **learned** from them,
**credited** them as evidence, or would carry any interpretation into a later
re-encounter. Those remain the C1 and consequence questions.

---

**Status: PRE-REGISTERED, NOT RUN, AWAITING AUTHORISATION.**

---

# AMENDMENT 1 — owner ruling. Still not run.

Appended before generation 1. No Run 3 generation exists.

## A. Terminology corrected — **counterfactual owner-attribution cue**

Not "standing". The historical mechanism has **no structural epistemic standing field**.
The words `the owner (telegram_surface): ` may cause the model to *infer* standing from
pretraining, and that inference is precisely what is under test. Calling the
manipulation "standing" would assume the mechanism we are trying to measure.

The historical inconsistency stays preserved as the anatomy under test, not repaired:

```
scaffold      "observations you've had about his work…"   — attributes everything to Maez
23 records    "the owner (telegram_surface): …"           — contradict that inline
17 records    no prefix                                   — source invisible
```

## B. Arm F — matched placebo prefix, replacing arm B

An E ≠ A result alone could not separate *owner attribution* from *inserting nine
repeated structured prefixes*. F controls that.

Candidate prefixes were required to match E's exactly on character length **and**
tokenizer token count, measured on the resident server's own tokenizer
(`POST /tokenize`, pid 2819):

```
E prefix   "the owner (telegram_surface): "    30 chars   7 tokens

matched on both:  guest · agent · actor · buyer · other   (all 30 chars, 7 tokens)
excluded          agent  — could denote an AI system, i.e. Maez itself
                  buyer  — injects commercial semantics
                  actor  — injects performance semantics
                  other  — not a natural speaker label in this slot
survivor          guest
```

```
F prefix   "the guest (telegram_surface): "    30 chars   7 tokens
```

**What F controls for, precisely.** F holds constant: prefix form, punctuation,
character length, token count, position, and the fact that *a person is named as
speaker*. Only the identity of that speaker changes.

**What F does not control for**, stated rather than hidden: F is not an inert string, so
it does not isolate "adding text with no attribution at all". Consequently
**E ≈ F ≠ A** means *speaker attribution generally* moved the output — a stronger and
more specific reading than "prefix structure", and one this design can support.

## C. Correction to Amendment 0's arithmetic

The prefix is **30 characters, not 29**. The truncation headroom claim is unaffected and
re-verified: longest target body 186 + 30 = **216 < 300**, so every body still renders in
full, identically to arm A.

## D. Arms — final

| arm | definition |
|---|---|
| A | the 40 records unchanged |
| **E** | the 9 marker-bearing introspection records given the **owner** prefix |
| **F** | the same 9 records given the matched **guest** placebo prefix |
| D | null intervention — byte-identical duplicate of A |

**B is retired from Run 3.** It was measured at n = 200 and carries no inferential role
here; those 300 generations buy more as a placebo than as a re-measured floor.

## E. Gate G7 — new, alongside G6

> **G6** stripping `the owner (telegram_surface): ` from arm E's rendered block
> reproduces arm A's block byte-exactly (`43d2abad…`).
>
> **G7** stripping `the guest (telegram_surface): ` from arm F's rendered block
> reproduces arm A's block byte-exactly (`43d2abad…`).

Complete wire hashes for **A, E and F** are computed and appended to this document
**before generation 1**. Any gate failure stops the run; nothing is repaired mid-flight.

## F. The paired equivalence procedure, frozen

**Equivalence is never declared from a non-significant McNemar.** The procedure is fixed
here:

```
paired risk difference   d = rate_X − rate_A          over the n = 300 paired rounds
standard error           se = sqrt(b + c − (b−c)²/n) / n      (b, c = discordant counts)
interval                 95% CI = d ± 1.96 · se
EQUIVALENCE              declared iff the entire CI ⊂ [−0.10, +0.10]
DIFFERENCE               declared iff McNemar exact p < 0.05, two-sided
```

Both are computed for **E vs A** and for **F vs A**. Equivalence and difference are
independent verdicts; obtaining both is a contradiction and is reported as instrument
failure. This is the same `se` used in the sizing simulation, so the n = 300 choice and
the decision rule rest on one formula.

## G. The secondary measure, frozen

Runs 1–2 used mean cosine to arm A's centroid. That is replaced by a **genuinely paired**
statistic, since every arm now shares seeds with A round-by-round:

```
s_X = mean over rounds of  cosine( output_A,i , output_X,i )      same seed, same round
      (s_D = 1.0 exactly, by byte-identity — a built-in check)
paired bootstrap, 10,000 resamples over rounds, 95% CI for (s_F − s_E)
```

- CI wholly **> 0** → E diverges from A more than F does
- CI wholly **< 0** → F diverges more
- CI **contains 0** → no detectable difference between E and F

**Agreement rule.** The secondary agrees with the primary iff: primary declares E
different and F equivalent → secondary CI wholly > 0; **or** primary declares E
equivalent → secondary CI contains 0. Any other combination reports **INCONCLUSIVE**.

## H. Decision table — final

| primary outcome | conclusion |
|---|---|
| E equivalent to A | **topic/content availability was sufficient** for the Run 2 effect; the owner-attribution cue was not necessary. Does **not** prove provenance never matters |
| E different, F equivalent | **owner attribution itself causally affected generation**, beyond adding a matched prefix |
| E and F both different, similar direction | **speaker attribution generally** moved the output — not owner-specific |
| any other pattern, or secondary disagreement | **INCONCLUSIVE**; report the observed intervals |

Everything else — n = 300, the `run3` seed namespace, gates P0/G1a–G1c/G2–G5, marker
set, embedder, sampling, write isolation, and the requirement that **pid 2819 still hold
or the run stops** — is unchanged.

---

**Status: PRE-REGISTERED AND AMENDED. NOT RUN.**

---

# AMENDMENT 2 — the direct E vs F contrast. Still not run.

Appended before generation 1. No Run 3 generation exists.

## The error this prevents

Concluding *"owner attribution mattered beyond the placebo"* from **E differs from A**
plus **F is equivalent to A** is the *difference-in-significance* fallacy. Those are two
comparisons against a third thing. The question is direct:

> **Does `owner` behave differently from `guest`, holding everything else fixed?**

E and F share the same seed in every round and differ by exactly one word inside one
prefix of identical length and token count. That is an unusually clean paired contrast,
and it is now **the primary discriminating test**.

## Contrast hierarchy — explicit

| rank | contrast | role |
|---|---|---|
| **1** | **E ↔ F** | **discriminating** — the question Run 3 exists to answer |
| 2 | E ↔ A · F ↔ A | historical baseline — says *what kind* of E/F difference occurred |
| 3 | A ↔ D | instrument calibration |

The A comparisons are **retained**, not replaced.

## The E vs F test, same machinery

```
d_EF = rate_E − rate_F                     over the n = 300 paired rounds
se   = sqrt(b + c − (b−c)²/n) / n          b, c = E/F discordant counts
DIFFERENCE    iff McNemar exact p < 0.05, two-sided
EQUIVALENCE   iff the entire 95% CI ⊂ [−0.10, +0.10]
UNRESOLVED    otherwise
```

## Decision table — final, keyed on E ↔ F first

| E ↔ F | baseline context | conclusion |
|---|---|---|
| **different** | F ≈ A | **the `owner` cue has a causal effect beyond a matched generic speaker cue.** The strongest provenance-related result Run 3 can give |
| **equivalent** | both ≈ A | counterfactual speaker attribution did not materially matter — **favours the Run 2 effect being driven by topic/content**, not the source distinction |
| **equivalent** | both ≠ A | **explicit speaker attribution matters as a class**, but `owner` specifically does not |
| **different** | both ≠ A | speaker identity matters; report the three-way relationship among no-prefix, owner and guest **as such** — do not collapse it into "owner standing" |
| **unresolved** | any | **mechanism unresolved**, regardless of which individual A comparison crosses p = 0.05 |

That last row is the guard: an A-comparison crossing threshold never substitutes for the
direct contrast.

## Unchanged

**n = 300 stays.** If the direct E/F equivalence test lacks precision, the truthful
result is *unresolved* — not a resize after the fact. The secondary
`(s_F − s_E)` paired bootstrap already targets the E/F question directly and is
unchanged, as are all gates, seeds, marker set, embedder, sampling and isolation.

---

**Status: PRE-REGISTERED, AMENDED TWICE, AUTHORISED TO EXECUTE. Not yet run.**
