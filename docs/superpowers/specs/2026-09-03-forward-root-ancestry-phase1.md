# Forward root ancestry, Phase 1 — LIVE CLOSED

Authorized 2026-09-03 after the render seam landed (`d221126`). Forward-only.
**Measurement structure, not a cognition change.**

## What an edge means, and what it does not

> **A parent/root edge means this artifact was genuinely available to the derivation.
> It does not mean it influenced the semantics, supported the conclusion, or was
> correct.**

`authoritative_root_ids` must never be read as "evidence supporting this conclusion".
We cannot know that yet.

> **Ancestry tells us where an interpretation could have come from. Replay tells us
> what actually mattered.**

## Schema

```
artifact_id
derivation_kind
parent_ids               exact input artifacts witnessed by the producer
authoritative_root_ids   transitive non-derived lived roots, where known
root_coverage            known | partial | unknown
epistemic_type           stored provenance, never inferred
```

## Rules

- **R1** A direct lived root — owner utterance, sensor observation, external fetch —
  roots to **itself** when its identity is authoritative.
- **R2** A Maez inference is an authoritative fact **that Maez made that inference**.
  Its *content* does not become independent evidence merely because the inference was
  itself a lived event.
- **R3** A derived artifact's roots are the **transitive union** of its parents' known
  roots.
- **R4** `known` — every parent's root ancestry is known. `partial` — some parents
  resolve and some do not. `unknown` — ancestry cannot be established.
- **R5** Historical missing ancestry **stays missing**. No text similarity, no
  timestamp proximity, no model guess may fabricate a parent or a root.
- **R6** Multiple descendants sharing a root remain **one root** for EIE/DIR.
- **R7** Ancestry never changes ranking, trust, standing, dream selection or recall.
- **R8** No root count enters model-visible cognition. This phase writes records; it
  does not speak.
- **R9** A parent edge proves availability and derivation ancestry, **not causal
  influence**. Causal replay tests influence later.

## Scope — two producers, deliberately

**`proactive_opinion` and `dream_proposal` only.** They are the confirmed amplification
loop and both already carry strong input-aperture receipts. No retrofit of every
producer in this commit; the schema extends producer-by-producer once these prove it.

## Checks

- **A1** both producers emit the full record; a missing field fails rather than
  defaults.
- **A2** R1 holds: a lived root's `authoritative_root_ids` is `[itself]`,
  coverage `known`.
- **A3** R2 holds: a Maez inference does not list its own content as an authoritative
  root for downstream artifacts.
- **A4** R3 holds: a derived artifact's roots equal the union of its parents' roots,
  deduplicated.
- **A5** coverage degrades correctly — one unresolvable parent yields `partial`, all
  unresolvable yields `unknown`.
- **A6** R5 holds structurally: no similarity, distance, embedding or timestamp-window
  call appears in the resolver.
- **A7** R6 holds: four descendants of one root compute EIE = 1, DIR = 4:1.
- **A8** R7/R8 hold: no ranking, selection or prompt path reads any ancestry field.
- **A9 — LIVE.** One natural proactive opinion and one natural dream each carry a
  record, and for the frozen overnight shape an analyst can compute
  `derived artifacts = 4, independent authoritative roots = 1`.

## Closure

> **Forward root ancestry Phase 1 — LIVE CLOSED for the witnessed producers.** New
> derived artifacts preserve mechanically established input ancestry and transitive
> authoritative roots without converting multiplicity into independent evidence.
> **Semantic influence remains unproven.**

## Sequencing

Subscribed Body v0 starts only **after** this lands — two new provenance-producing
systems must not change at once. It then runs in parallel with Step 3 (causal replay),
since both stay shadow-only.


---

## LIVE WITNESS — SATISFIED, both producers

**Proactive** — `9775cd29349941db`, the natural 11:28 check-in:

```
parents 20   roots 9   coverage partial
roots by type: telegram_exchange × 9
11 of the 20 parents were proactive_opinion or reasoning — none became a root
```

**Dream** — proposal `143`:

```
parents 40   roots 29   coverage partial
roots by type: telegram_exchange × 29
parents: telegram_exchange 29 · proactive_opinion 9 · reasoning 2
11 derived parents — none became a root
```

R2 is the rule that mattered on real data, twice. Every root in both records is an
owner-bearing exchange; not one of the twenty-two derived parents was promoted to an
authoritative root. That Maez inferred remains an authoritative fact; the **content** of
those inferences never became independent evidence.

Coverage is `partial` in both, correctly: those derived parents predate ancestry
recording, so their own roots are unknown and the record says so rather than claiming
`known`.

> **Forward Root Ancestry Phase 1 — LIVE CLOSED for the witnessed producers.** New
> derived artifacts preserve mechanically established input ancestry and transitive
> authoritative roots without converting multiplicity into independent evidence.
> **Semantic influence remains unproven** — that is what causal replay is for.

## Next

Milestone 2, MIND track: causal replay on the frozen overnight amplification case.
Producer coverage is **not** widened; the schema extends producer-by-producer later.
