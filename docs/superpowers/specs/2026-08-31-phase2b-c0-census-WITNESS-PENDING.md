# Phase 2B-C0 — Candidate Aperture Census: pre-registered closure, witness PENDING

Implementation `a6219c4`. Activated 2026-08-31 17:33 CDT
(`aperture_enabled() = True`, `formation_enabled() = False`, pid 3582784).
**Nothing is closed. No C1 design begins until this closes.**

## The closure wording, fixed BEFORE the evidence exists

C0 runs **downstream of the finalised reply**, so it must not be closed as
*"all existing candidates were inside a completely known search aperture"* —
that phrase implies an aperture available to current cognition, which C0 does
not build. The permitted closure is narrower:

> **Phase 2B-C0 Candidate Aperture Census — LIVE CLOSED.**
> On an ordinary turn, the substrate exhaustively enumerated the complete
> durable interpretation-candidate population by identity and digest, with known
> coverage. Selection did not run, delivery was not attempted, and no candidate
> content entered model-visible cognition.
> **The enumeration occurred downstream of the finalized reply; therefore this
> does not establish that candidates were available to current-turn cognition or
> that any retrieval/recognition process occurred.**

C1 is the phase that creates the first **pre-cognition search/recognition
aperture**. It must not inherit credit for something C0 never did.

## Pre-registered store anchor

Recorded now, before any receipt exists, so reconciliation cannot be fitted
afterward. Formation is **OFF**, so the durable population cannot grow during
the wait — the anchor below is therefore the population at enumeration time.

```
logs/interpretation_candidates.jsonl
  sha256          3040630ef5273bb36b657ec3377f0e98ab869cecb37ce8ef004b4e14894804a7
  total rows      9   (8 Epoch-1 non-candidate outcomes + 1 candidate)
  candidate rows  1
  member identity ic-6f026a7b8581
  content_digest  479a2be17d21a19388ff4b0458daf893dbb685e24402fb5f0617992d85c39f32
```

## Grading — the ten C0 requirements, plus two hard boundaries

| # | requirement |
|---|---|
| 1 | complete exhaustive candidate aperture over the current candidate population |
| 2 | producer-side receipts with full candidate identity/hash and known coverage |
| 3 | orthogonal aperture / selection / delivery state |
| 4 | selection permanently `not_run` |
| 5 | delivery permanently `not_attempted` |
| 6 | current cue linked by trace identity/hash, not copied into candidate storage |
| 7 | zero candidate text in model-visible prompts |
| 8 | zero changes to planner/synthesis behaviour |
| 9 | no Chroma, dream, reflection, M1, soul, self-model or standing connection |
| 10 | offline proof that C0 changes only telemetry/store ancestry and not one byte of ordinary cognition |

**Which part of the anchor is load-bearing.** The file-level sha256 is a
*corroborating* frozen-store witness — useful for showing the store did not move
during the wait. The **load-bearing proof is candidate identity + content digest
reconciliation**. A harmless storage-format or file-level difference must not
invalidate a causally correct witness, and conversely a matching file hash must
never be accepted in place of identity reconciliation.

**Hard boundary A — identity reconciliation, not count equality.**
With one candidate, "exhaustive" must not become trivially true by arithmetic.
The witness must prove

```text
durable candidate population at enumeration time  ==  receipt member identities
```

**by identity and digest against the anchor above** — not by
`candidate_count == 1` and `len(members) == 1`.

**Hard boundary B — a malformed row fails closure outright.**
If the reader encounters any unreadable or malformed row, the whole witness
becomes `coverage_unknown` and **does not close**, even if the known candidates
happen to reconcile. Negative or partial coverage is not a passable census.

## Kept in view

> **Being inside the search space is not remembering. Being selected is not
> remembering. Remembering requires evidence that the past actually crossed into
> present cognition.**

C0 exists to prove only that the past sits in a completely enumerable place, and
that simply being there is still not remembering.

## After closure — the question NOT to answer yet

> **What mechanism is allowed to notice that something happening now is
> connected to something Maez interpreted before?**

Vector retrieval, lexical retrieval, ordinary memory retrieval, a generic LLM
relevance judge, and a Maez-native recognition organ are not interchangeable
implementations — each is a different theory of remembering, and even a native
recognition pass can *induce* the phenomenon by asking for recognition. That
ruling comes after C0 is proven, not before.

## Sequence

> **Formation:** did Maez already form this? — **closed.**
> **Aperture census:** does the old interpretation sit in a completely
> enumerable place? — **this witness.**
> **Recognition:** did this new situation evoke it? — not designed.
> **Delivery:** did it actually enter cognition? — later.
> **Consequence:** what happened afterward? — later still.
> **Learning:** still nowhere in the system.
