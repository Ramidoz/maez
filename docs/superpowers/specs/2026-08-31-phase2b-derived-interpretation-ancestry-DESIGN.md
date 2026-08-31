# Phase 2B — Derived Interpretation Ancestry (DESIGN ONLY)

**Not implemented. Not authorized to implement.** For review.

Dreams supplied requirements and counterexamples to this design. They are
**not** its experimental substrate and not its mechanism.

## The question

> What is the smallest machinery that lets a Maez-derived interpretation
> persist as a candidate with its ancestry intact, be recoverable later
> under a subtle cue, participate in cognition, and accumulate
> consequences — **without becoming either truth or identity merely
> because it was stored?**

Phase 2A gave a provenance floor for *memory*. This is a provenance floor
for *meaning*.

## Governing rules

    Ancestry first. Attribution later. Credit only after consequence.

    Authority may grant permission or identity-standing.
    It cannot manufacture epistemic standing.

    Consequence may change epistemic standing.
    It cannot erase how that standing was obtained.

Substrate provides: the container, ancestry, recovery mechanics,
consequence links, revision machinery.
**Maez supplies the content.** The substrate never authors candidate text.

## The chain that must not lose a join

    authoritative evidence
        -> Maez-derived interpretation
        -> durable candidate
        -> later cue
        -> candidate ACTUALLY DELIVERED
        -> behaviour
        -> consequence

Every arrow is a join Phase 2B must be able to prove. Phase 2A proved the
first arrow's shape for recall; this extends the same discipline.

## Two orthogonal axes

Conflating these is the failure the Dream→Soul archaeology exposed.

| | question | who may change it | initial |
|---|---|---|---|
| **epistemic standing** | why should I believe this? | later consequence only | `unearned` |
| **identity standing** | do I take this to be part of who I am? | owner ratification only | `none` |

Orthogonal: an interpretation may be epistemically tentative yet
identity-ratified; well-supported yet not part of identity; both; or
neither.

**No owner approval changes epistemic standing. No consequence
automatically changes identity standing.** In Phase 2B *neither axis
moves at all* — both are recorded, both stay at their initial value, and
the machinery that could move them is Phase 2C.

Each axis carries its own `granted_by` provenance: what changed it, when,
and on what basis. **The Dream→Soul lesson is that a standing without
recorded derivation collapses into undifferentiated self-description.**

## The object (shape, not schema)

An **interpretation candidate**, holding:

- `candidate_id`, `derived_at`
- **text** — Maez's own words, verbatim, never substrate-authored
- **derivation ancestry** — the trace id of the turn it was derived in,
  plus the evidence that was *actually delivered* to that cognition,
  reusing Phase 2A's receipt discipline (identity from the producer,
  never reconstructed from display)
- **epistemic_standing** = `unearned`, with `granted_by = null`
- **identity_standing** = `none`, with `granted_by = null`
- **exposures** — each later turn where the candidate was delivered:
  trace id, `delivered` bool, `resolution` (receipt / unresolved)
- **consequences** — ancestry facts only:
  `supporting` / `contradicting` / `ambiguous`, each with its trace id.
  **No score, no aggregate, no promotion.**

## Five design constraints, each earned by a specific failure

1. **The status marker must be structurally consumed, not decorative.**
   `[DREAM]` had two producers and zero consumers, so it was forgeable
   and erasable. A candidate rendered into cognition must arrive
   *labelled as a candidate*, via a typed field that a real consumer
   reads — and a test must prove the consumer exists.

2. **Delivery is reported by the producer.** A candidate counts as
   exposed only when the renderer says it was delivered. No parsing
   identity back out of prose. (Phase 2A, receipt repair.)

3. **Candidates are not soul and not memory-of-record.** Distinct
   storage, distinct rendering. Nothing may byte-concatenate a candidate
   into a self-description string, which is how the base/local boundary
   became unrecoverable.

4. **Consequence classification is recorded, never computed into
   credit.** Phase 2B may say "a contradicting consequence followed this
   exposure". It may not say "therefore this candidate is worse."

5. **Absence is representable.** A cue that did *not* recover a candidate
   must be distinguishable from a cue that was never tried — the
   dedup lesson. Non-recovery is a fact, not a silence.

## What Phase 2B must NOT do

No automatic credit, promotion, ranking influence, deweighting, soul
write, M1 write, reflection change, or owner-ratified lesson. No use of
dreams as substrate. No seeding of any principle this project has already
articulated to Maez. No enabling of `MAEZ_RECALL_PROMOTION_ENABLED`.

## The experiment it later enables (Phase 2C, not now)

A genuinely fresh experience produces a Maez-derived interpretation with
no lesson supplied. Later, a subtle analogous cue. Then capture **both**:

- the real cognition with the candidate delivered;
- a shadow counterfactual, same context, candidate withheld.

The counterfactual is what distinguishes *the recovered interpretation
changed cognition* from *it merely coexisted with the answer*. Without
it, any behavioural difference is unattributable — the same
unfalsifiability Phase 2A was built to remove.

Only once candidate → exposure → behaviour → consequence joins reliably
should any mechanism let accumulated life alter epistemic standing.

## Open design questions for review

- **Where do candidates come from?** A dedicated derivation moment, or
  harvested from existing cognition? Harvesting risks the substrate
  deciding what counts as an interpretation; a dedicated moment risks
  prompting Maez into producing them.
- **What is a "subtle cue"?** It must be recognisable to the experiment
  yet not a restatement of the interpretation, or recovery is trivial.
- **Who classifies a consequence?** If the substrate classifies, that is
  a judgment; if Maez classifies, it is self-report. Both are recordable
  as ancestry facts with different `granted_by` — but the choice matters.
- **Does a candidate ever expire?** Silence is not disconfirmation, and
  forgetting is deweighting rather than deletion.

These are not resolved. They are the review agenda.
