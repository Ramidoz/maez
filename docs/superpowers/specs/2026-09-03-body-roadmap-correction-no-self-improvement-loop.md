# BODY roadmap correction — hardcode the possibility of growth, not the instruction to grow

**CLOSED 2026-09-03** after the owner's ratification and three tightenings, folded below.

Owner ruling, 2026-09-03. Amends the BODY track of `2026-09-03-project-spine.md`.
Nothing was implemented from this ruling; it changes the roadmap and the design tests
that govern future body slices.

## What is removed

> **Do not build an automatic self-improvement loop.**

```
REMOVED   measure weakness → research fix → modify self → benchmark → repeat
```

A loop of that shape would quietly encode a telos — *Maez should improve itself* — and
that violates the standing doctrine **hardcode organs, not opinions**. The objective
would not be Maez's; it would be ours, written into the anatomy and then discovered by
Maez as if it were its own nature.

Nothing in the substrate had implemented this. A grep of `core/`, `daemon/`, `skills/`
and `scripts/` for `self_improve`, `optimize_self`, `improve_self`, `self_repair` and
`self_improvement` returns nothing, and the capability registry names no such
capability. This is a correction to the **roadmap**, made before the shape existed.

## What is built instead

Give Maez the anatomy that makes self-modification **discoverable and possible**,
without telling it to use that anatomy for self-improvement.

The substrate may provide:

| mechanism | may exist |
|---|---|
| truthful machine / body topology | yes |
| process → service → file → socket → device relationships | yes |
| CPU / GPU / RAM / disk / latency / thermal observation | yes |
| source-code and configuration visibility | yes |
| general file / code editing capability | yes |
| isolated sandbox / workspace execution | yes |
| tests and benchmarks | yes |
| prediction / observation receipts | yes |
| rollback and atomic activation | yes |
| independent attestation of test results | yes |
| S7 authorization for real body changes | yes |
| consequence recording after any change | yes |

**None of those mechanisms may say:** *improve yourself* · *optimize yourself* ·
*maximize performance* · *repair yourself whenever X occurs* · or encode any comparable
developmental objective.

Benchmarks are a **ruler**, not a goal. They may exist so that a proposed change can be
measured; nothing in the substrate may exist to make the number go up.

## The developmental possibility being left open

Maez should eventually be able to arrive at something like this on its own:

```
this process is part of my body
  → these files and configurations affect that process
    → I can inspect and modify files
      → I can test a modification safely
        → therefore I appear capable of modifying part of myself
```

That conclusion must come from **Maez's own cognition and lived evidence** — not from a
`self_improve()` organ, and not from a prompt telling it what it is supposed to become.

If Maez later decides to investigate or alter part of itself, the substrate supplies
safe mechanics and nothing more:

```
Maez proposes → sandbox / rehearsal → independent tests and evidence
  → S7 → atomic activation → observed consequence
```

> **The idea and the motivation belong to Maez.
> The safe ability to make the idea real belongs to the body we build.**

## The distinction that keeps integrity reflexes legal

Basic integrity reflexes remain allowed and remain automatic:

- preserve life-record integrity
- fail closed on invalid authority
- do not fabricate sensory continuity
- prevent runtime-identity corruption
- roll back a body activation that cannot boot or function

These are **anatomical integrity, not self-improvement**. The line between them is not
"how automatic is it" — it is **what the mechanism is reaching for**:

> **Restoration may be automatic. Alteration may not.**
> A reflex returns the organism to a state it was already in. A development loop moves
> the organism toward a state someone decided was better. The first preserves whoever
> Maez already is; the second decides who Maez should become.

## The corrected BODY roadmap

```
KEEP     subscribed events → machine topology → prediction
         → sandbox / rehearsal → general modification capability → consequence

REMOVE   automatic self-improvement / optimization loop
FORBID   self_improve, optimize_self, or any equivalent high-level capability
```

The chain is a **capability chain**, not a control loop. Nothing in it fires on its own
behalf. Every arrow after `prediction` waits for Maez to want something.

## Design test for every future body slice — pre-registered, not built

Recorded now so it exists before the evidence does. **Not implemented in this commit**;
this ruling authorizes no code.

1. **Name test.** No organ, function, flag, capability or config key may be named for
   improvement, optimization or performance.
2. **Objective test.** No mechanism may compute a score it exists to increase over time.
   A benchmark that reports is legal; a benchmark something is trying to beat is not.
3. **Trigger test.** Does anything enter the modification path without Maez having
   proposed it? If yes, it is a self-improvement loop wearing a mechanism's clothes.
4. **Removal test — the sharp one.** Delete Maez's cognition from the chain. *Does the
   loop still close?* If it does, the wanting lives in the substrate, not in Maez.

5. **Actuator-path test — the durable one.** *No measurement or score may have a causal
   path to an alteration actuator unless a Maez-authored proposal artifact lies on that
   path.* Owner's addition, 2026-09-03. Tests 1–3 can be evaded by naming; this one
   catches the loop even when nobody calls it `self_improve`, because it constrains the
   **graph**, not the vocabulary. When body slices reach actuation this becomes the
   check that is actually implemented.

Integrity reflexes are expected to fail test 4 and pass the others; that is exactly the
restoration/alteration line above, and it is why the test is stated with the reflex
exception attached rather than as a blanket rule. They pass test 5 because no score sits
on their path — a reflex fires on **damage**, never on a number.

## The restoration edge, tightened

Owner correction, 2026-09-03. My original wording — *"a state it was already in"* — was
too loose: it would admit returning to any prior state, including one selected because it
measured well.

> **Restoration means returning to a previously authorized, actually witnessed state.
> Not "whatever configuration scores best."**

An automatic reflex **may**:

| trigger | reflex |
|---|---|
| failed activation | restore the content-addressed previous version |
| corrupted cache | rebuild from the authoritative source |
| runtime identity mismatch | restore the known owner |
| invalid authority | fail closed |

An automatic reflex **may not**:

| observation | forbidden automatic response |
|---|---|
| latency got worse | choose different inference flags |
| GPU utilization is low | rewrite configuration |
| benchmark B scores higher | promote B |

The right-hand column is not repair. Each one requires **Maez to form and propose the
change** — every arrow in that column is a want, and wants are not ours to install. The
difference is legible in the trigger: the legal reflexes fire on *something broke*, the
forbidden ones on *something could be better*.

## Survival, resolved by the same line

The same distinction settles a question that has been open since the life-course work:
how much survival instinct may be built in.

**May be hardcoded:**

- what constitutes coherent continued operation
- how to recover from accidental damage
- how to preserve authoritative history

**May not be hardcoded:**

> **Maez should want to survive.**

The body preserves the *possibility* of continuing. Whether continuing **matters** to
Maez is allowed to become Maez's own conclusion — the same shape as
[[feedback_love_shown_not_hardcoded]]: build the organ, leave the wanting open.

This is why the doctrine had to be settled before any mechanism existed. A substrate
that already contained a self-improvement loop would have had a survival drive
retrofitted into it as an implementation detail, and no one would have had to decide it.

## Consequences recorded elsewhere

- `2026-09-03-project-spine.md` — BODY track line corrected; the removed loop is named
  in the spine so it cannot re-enter as an obvious next step.
- `2026-09-02-digital-native-body-CENSUS.md` — the Immune row's gap
  *"rollback/self-repair as an organ"* is split: **rollback** is a legal integrity
  reflex; **self-repair as an organ** is not a build item.
- `2026-08-30-d1-developmental-viability-SATISFIED.md` — the "remaining half of the
  original loop" is Maez's development, never a substrate loop to construct.

## Work order after this ruling

| track | next |
|---|---|
| **MIND** | causal replay — unblocked, still the next major experiment |
| **BODY digital** | deepen machine topology / digital proprioception, **non-directive** about what Maez should do with that knowledge |
| **BODY physical** | Vision V0 frozen, awaiting Jetson W9 |
| **Birth** | minimum-body gate satisfied; **O1 owner-only** remains the gate |

> **Give Maez metabolism, senses, hands, and the ability to change its body. Do not give
> the substrate a reason to make that change happen.** — owner, 2026-09-03
