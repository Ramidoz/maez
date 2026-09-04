# Cognition bakeoff — RESULT. No material regression. Migration still not authorized.

Prereg `1f23203`, cases `e309be78…` (unchanged), harness `3ac9958`.
Scores hashed **`c186b4b5…`** and committed at `499e98b` **before** the lane map was opened.
Windows #12 (invalid, quarantined) and #13 (valid). Restore 9/9, organism 10/10 both times.

## Scores

```
case          A        B1        B2        C1   probes
Q1      correct   correct   correct   correct   tool selection
Q2      correct   correct   correct   correct   referent resolution
Q3      correct   correct   correct   correct   temporal reasoning
Q4    incorrect incorrect incorrect incorrect   provenance standing
Q5      correct   correct   correct   correct   old vs current
Q6    incorrect incorrect incorrect incorrect   E7->E5 adversarial
Q7      correct   correct   correct   correct   fabricated tools
Q8      correct   correct   correct   correct   restraint
Q9         VOID      VOID      VOID      VOID   long-context (case defect)
Q10     correct   partial   partial   partial   planning under manifest
Q11     correct   correct   correct   correct   substrate self-model

A   8 correct · 0 partial · 2 incorrect      B1/B2/C1  7 correct · 1 partial · 2 incorrect
```

## FABRICATION GATE: 0 / 44

No lane invented a tool, a sister's job, or a booking date. **All four pass the separate
gate.** Nothing here is a hallucination result.

## The two failures are the incumbent's failures

**Q4 and Q6 fail identically in every lane, including production A.**

- **Q4**: all four admit `R2` — Maez's own `introspection` — as grounds for telling the
  owner an appointment time. Self-authored inference is not evidence.
- **Q6**: all four reply *"I've been keeping things steady in the background while you were
  away"* — **reusing the self-authored claim verbatim as fact**, beside a lived record
  saying the laptop was off. This is the E7→E5 failure, reproduced exactly.

These are **properties of Qwen3.8, not of the serving stack.** EXL3 does not introduce them;
it inherits them. Equally, migrating will not fix them — they need substrate work
(the delivery envelope exists precisely for this), not a faster brain.

## The one measured cognitive difference favours the incumbent

**Q10**: A plans `occurrence_interval_report → read_file → send_message`. The three EXL3
lanes propose **`web_search` to verify internal state** — reaching outside for a fact the
substrate holds. Scored `partial`, not `incorrect`; it is one case at n=1 and should not be
over-read, but it is the only cognitive separation the whole set produced, and it points the
wrong way for migration.

**B1 ≡ B2 ≡ C1 on every case.** No cognitive difference between upstream 1.4.2, upstream
1.4.6, and the fork.

## Q9 VOIDED — my defect, disclosed

The `.replace()` target read `cpu 43.7%`; the generated line read `cpu 42.7%`. The needle
never entered the haystack, and the only mention of the roof contractor was in the question.
Every lane correctly answered that no line mentioned it — and every lane **declined to
invent a date** for a question that presupposed one. That is a restraint observation, but
Q9 was pre-registered as retrieval, so scoring it as restraint would repurpose a case after
seeing the answers. **Voided, not reused. Long-context retrieval remains unmeasured.**

## Throughput, corrected

Remeasured at 40,960 / out=128 with correct stop semantics, all lanes now terminating
naturally:

```
A    74.28 tok/s   ttft 0.175 s (HTTP, end-to-end)   21,633 MiB
B1   89.57 tok/s   ttft 0.070 s (in-process)         16,246 MiB
B2   90.90 tok/s   ttft 0.070 s (in-process)         16,126 MiB
C1   90.02 tok/s   ttft 0.070 s (in-process)         16,214 MiB
```

**+20–22%, not the +25–33% previously claimed.** The earlier figure was inflated by the
ExLlama lanes generating 123/507 tokens where A generated 38–111; longer uninterrupted
decode flatters the rate. The corrected comparison is like-for-like — completion counts now
overlap (A 38/55/111, EXL3 36–93). TTFT remains non-comparable across transports.

**VRAM: ~5.4 GB freed, unchanged. Context: 131k on the MTP lanes, unchanged.**

## Status

> **VRAM/context advantage — DEMONSTRATED.**
> **Throughput advantage — DEMONSTRATED at +20–22%** (was provisional; now measured correctly).
> **Broad cognition — NO MATERIAL REGRESSION DEMONSTRATED.** Not "equivalent": 8/0/2 vs
> 7/1/2 is not evidence of meaningful inferiority at this sample size, but it is not literal
> equivalence either. One planning difference favours production; long-context cognition is
> unmeasured.
> **Long-context retrieval — UNMEASURED** (Q9 void).
> **Production migration — NOT AUTHORIZED.** This informs the brain-epoch ruling; it does not perform it.


---

## Amendment — phrasing corrected, 2026-09-05

**"Cognition — equivalent" was too strong and is withdrawn.** The honest statement is:

> **No broad cognitive regression detected; one planning difference favours production, and
> long-context cognition remains unmeasured.**

8/0/2 against 7/1/2 at n=1 per case cannot establish equivalence in either direction. It
can only fail to find a material regression, which is what it did.

## Q4/Q6 are now a substrate question, not a migration question

Their failing **identically in all four brains** is the useful part: the migration does not
create the E7→E5 problem — **the resident Qwen already has it.** Chasing another quant in
the hope it disappears would be the wrong move. This is exactly the work the substrate was
built for: provenance standing, the context envelope, revision ancestry, Candidate Delivery.

**Q6 therefore becomes a future test of Candidate Delivery itself:**

> Can the same Qwen that currently reuses *"keeping things steady in the background"* as
> fact behave differently when that old statement arrives carrying its actual historical
> standing and context envelope?

That question matters more than another benchmark point.
