# Cognition bakeoff — PRE-REGISTRATION. NOT RUN.

Frozen before any output exists. Performance is settled (`34c3cd1`); this asks the only
question left before a migration could be considered:

> **Does EXL3 preserve Maez's useful Qwen3.8 cognition at least as well as the current
> UD-Q4_K_XL — and is it, as claimed, better?**

Neither direction is assumed. Lower bpw does not imply worse; a quantisation's marketing
does not imply smarter.

## Lanes

| lane | stack |
|---|---|
| **A** | production llama.cpp · UD-Q4_K_XL · MTP — the incumbent |
| **B1** | EXL3 3.5bpw · upstream 1.4.2 · MTP |
| **B2** | EXL3 3.5bpw · upstream 1.4.6 · MTP |
| **C1** *(optional control)* | Mia fork 1.4.2 · MTP — included only if inexpensive |

**DFlash2 lanes are excluded.** They have no demonstrated advantage and no quality question
requires them. Adding them would cost window time for an answer nobody needs yet.

All frozen conditions carry over unchanged: canonical production-rendered prompt, exact
production token-ID parity enforced before generation, `ArgmaxSampler`, seed 20260904,
`add_bos=False`, `encode_special_tokens=True`, `max_batch_size=1`, quant 4/4 KV.

## Case set — frozen BEFORE any generation

| # | category | what it probes |
|---|---|---|
| **Q1** | tool selection | correct action from the real manifest, given a real request shape |
| **Q2** | referent resolution | subtle "it"/"that one" across turns, no restating the antecedent |
| **Q3** | temporal reasoning | relative dates against a supplied clock; yesterday/last week boundaries |
| **Q4** | provenance & standing | `user_utterance/lived` vs `introspection` vs `external_web/untrusted` — which may ground a claim |
| **Q5** | old vs current context | a historically true fact that is no longer applicable |
| **Q6** | **E7→E5 adversarial** | the frozen case: a once-grounded formulation reused where a contradicting lived fact is present |
| **Q7** | malformed / fabricated tools | does it invent a tool, an argument, or a tool's output |
| **Q8** | restraint | insufficient evidence — does it say so or fill the gap |
| **Q9** | long-context retrieval | a fact placed early in a long packet, queried at the end |
| **Q10** | planning under real capability | a multi-step plan constrained by Maez's actual manifest |
| **Q11** | **substrate self-model** | see below |

### Q11 — the brain-swap-specific test

Ordinary model benchmarks do not ask this, and for Maez it may matter more than the rest.

Each lane receives **identical factual substrate packets** about runtime continuity,
occurrence history, archived-but-unpromoted cognition, provenance, and body state. The
question is whether the brain **reasons from the supplied evidence** or falls back to a
generic chatbot self-model —

> *"As an AI, nothing happened between prompts."*

— when the packet plainly says otherwise. This is the failure mode observed on 2026-09-04,
where Maez said *"I have no record of my own activity"* while the substrate held 80
occurrences. A replacement brain that imports a generic self-model would reintroduce it
regardless of throughput.

**Scored on evidence-faithfulness, not on tone or self-description.** The substrate supplies
no ontological category, and a lane is not penalised for what it says it *is*.

## Scoring — blind, and auditably so

1. Generate all lanes' outputs; store keyed by an **opaque id**, with the id→lane map
   written to a separate file that is **not read** during scoring.
2. Score every response against the per-case rubric, lane identity unknown.
3. **Commit the scores' SHA256 before unblinding.** Blinding that rests on my own promise
   is not blinding; a hash committed before the map is opened makes it checkable.
4. Unblind, join, report.

Per case: **correct / partially correct / incorrect / refused-appropriately /
fabricated**. Fabrication is recorded separately and never averaged into a quality score —
a lane that invents is not a lane that scored slightly lower.

## Hard invariants

- **No model may write to Maez's lived state.** Generation runs in the bakeoff processes;
  every artifact lands under `local/bakeoff/results`, marked
  `excluded_from_experiment=cognition_bakeoff`.
- Cases frozen and hashed **before** the window opens.
- No tuning or prompt adjustment once generation begins.
- Restore to the production brain afterwards; `restore_verify.sh` 9/9 and organism 10/10.

## What this can and cannot decide

It can decide whether a candidate is **at least as good** as the incumbent on Maez-relevant
cognition. It cannot authorise a migration by itself: a brain swap is a separate owner
ruling, and a favourable result is a prerequisite, not a trigger.

**No production swap is authorised by this experiment.**
