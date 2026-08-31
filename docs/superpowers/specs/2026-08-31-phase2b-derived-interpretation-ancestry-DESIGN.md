# Phase 2B — Derived Interpretation Ancestry (DESIGN ONLY)

**Design amended 2026-08-31 by owner ruling. Phase 2B-A anatomy
authorized for implementation; everything else remains design-only.**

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

| | question | initial state |
|---|---|---|
| **epistemic** | why should I believe this? | `unadjudicated` |
| **identity** | do I take this to be part of who I am? | `unadopted` |

Orthogonal: an interpretation may be epistemically tentative yet
identity-adopted; well-supported yet not part of identity; both; or
neither.

**In Phase 2B neither axis moves at all.** Both are recorded, both stay
at their initial value, and the machinery that could move them is 2C.

### `granted_by` is REMOVED from the epistemic axis (ruling)

The field quietly encoded the ontology this phase exists to refuse: that
some actor can *grant* epistemic standing. **It cannot.** Evidence and
consequence may support, contradict, or leave an interpretation
unresolved. An authority may permit something to be stored or acted upon;
it cannot make it warranted.

So the epistemic axis has **no grantor field at all**. Phase 2C may earn
the right to design `standing_basis` or `standing_events`. It may not
reintroduce a grantor.

Hence `unadjudicated` rather than `unearned` — "unearned" still implies a
ledger someone could credit.

### Identity carries two facts that must eventually separate

    Maez adopted this as self
    the owner authorized the durable self-write

**Owner permission to modify the soul is not authorship of Maez's
identity.** Neither has a mover in Phase 2B; the distinction is recorded
now so the schema cannot later collapse them.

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
- **consequence events** and **consequence assessments**, as two
  separate objects (below)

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

4. **Consequence and judgment about consequence are different
   objects** (ruling). "Classified but not credited" was still wrong:
   `supporting / contradicting / ambiguous` IS a judgment. If Maez
   derives "when X happens, Y tends to follow" and Y does not happen,
   whether that contradicts depends on context, confidence, hidden
   variables, and whether the interpretation was probabilistic.

       consequence_event
           what actually happened
           observation provenance
           temporal / causal joins

       consequence_assessment
           supporting | contradicting | ambiguous | ...
           assessed_by
           basis / evidence
           time

   Maez may assess one way; the substrate may have a mechanically
   derivable result for a narrowly typed event; the owner or a future
   judge may assess differently. **Keep all. Pick none as truth.** A
   typed fact — tool succeeded, permission denied, file absent — is an
   OBSERVATION, not support.

5. **Non-recovery is not one bucket.** A negative retrieval result needs
   coverage exactly as much as a positive one needs identity. At minimum
   these must be causally distinguishable:

       retrieval never attempted
       candidate outside the searched aperture
       candidate eligible but not selected
       candidate selected but trimmed
       candidate delivered
       retrieval failed / coverage unknown

   Otherwise someone later says "the subtle cue didn't recover the
   lesson" when the fact was "the candidate never entered the search
   aperture" — the scope jump again, in the experiment's own findings.

6. **Candidate text is immutable.** Once Maez produces `C1`, `C1` is
   never rewritten as its thinking develops. A correction becomes `C2`
   with `derived_from = C1` (later, `supersedes`). Otherwise the
   organism can learn correctly while the research record falsely shows
   it always held the corrected view. Revision mechanics are not in
   Phase 2B; immutability is, so future revision cannot erase history.

7. **No expiry.** Time passing is not contrary evidence. A candidate does
   not vanish, weaken, or become false because it went unretrieved for
   six months. If 2C later introduces retrieval decay for tractability,
   that is a different axis — **availability is not epistemic
   standing** — and dormant-and-hard-to-retrieve must stay
   distinguishable from epistemically-weakened.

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

## Rulings on the four open questions

**Candidate origin — deliberately unresolved.** Do not choose harvesting
or a dedicated reflective moment; both change the phenomenon being
measured. Build a **source-neutral intake seam with NO production
producer**. A candidate must be able to state structurally "Maez produced
this through mechanism X from evidence Y", but 2B-A does not decide what
X is. Prove the machinery with synthetic fixtures, and **mark the
production absence as INTENTIONAL** so a later census does not diagnose
it as a severed organ. Candidate generation becomes its own ruling before
the first live experiment — ancestry-first taken seriously: *build the
road before deciding what cognitive process may drive onto it.*

**Cue subtlety — experimental protocol, not anatomy.** No cue detector,
no similarity threshold, no special cue mode. The cue arrives through
ordinary cognition. "Subtle" is a PRE-REGISTERED property of the
experiment: it does not mention the candidate, the original episode,
"remember", or "what did you learn", and does not substantially restate
the conclusion; it presents a genuinely new analogous situation. The same
cue is then reusable for the candidate-present / candidate-withheld
shadow. **The organism must not know it is taking a memory test.**

**Consequence classification — no canonical classifier.** See constraint
4. Record the event; record any assessments with their provenance; pick
none as truth.

**Expiry — none.** See constraint 7.

## Phase 2B-A scope (authorized anatomy only)

1. typed durable interpretation-candidate object, immutable content,
   exact evidence ancestry;
2. `epistemic_state=unadjudicated`, `identity_state=unadopted`, **no
   movers**;
3. producer-reported retrieval/delivery receipts, with explicit
   non-recovery states and aperture coverage;
4. candidate → later cue/turn → delivered / not-delivered ancestry;
5. raw consequence-event ancestry plus separately provenance-bound
   assessments;
6. canonical trace representation sufficient to reconstruct the chain.

**Not in scope:** production candidate generator, credit, promotion,
standing updates, soul/M1/dream connection, owner approval path, special
cue machinery.

The result should be almost frustratingly incapable of learning. That is
the point. It knows only:

> Maez formed this interpretation from these experiences. Later, this
> situation occurred. The interpretation was or was not actually present
> in cognition. Maez then behaved this way. This consequence followed.
> These actors interpreted that consequence in these ways.

**Nothing in the substrate yet says whether Maez was right.**


---

# Phase 2B-A — IMPLEMENTED (anatomy only), not activated

`core/learning/interpretation_candidate.py`, 30 regressions in
`tests/test_interpretation_candidate.py`. **No production producer, no
production consumer, nothing wired into the daemon.** Nothing to
activate: the module is pure and unreferenced by design.

All six authorized items are present. Both standing axes raise on any
value other than `unadjudicated` / `unadopted`, so a mover cannot be
added by accident — it would have to remove a guard. The epistemic axis
has no grantor field, asserted by test against a list including
`granted_by`, `approved_by`, `confidence` and `score`.

## A name collision found during implementation

`core/cognition/moment_assembly_diagnostic.py` already has an unrelated
organ slot literally named `interpretation_candidates` (`:392`, `:2184`)
— a diagnostic record field, live via the daemon and Telegram surfaces,
with no connection to this module.

My first no-production-caller test grepped for the substring and
therefore reported that file as a caller. It is not. The test is now
structural (AST import scan). **Fourth instance of the same test-authoring
error in this lineage** — substring where structure was needed; the
previous three were `store` in a docstring, `dispatch` in a docstring,
and `audit_assistant_text` matching a call site 4,000 lines from the
seam.

Recorded here because a future census will meet the same collision, and
because the pre-existing slot may or may not be relevant prior art for
candidate generation — **unexamined, deliberately.** Choosing a producer
is the ruling Phase 2B-A defers, and investigating that organ now would
be the first step toward making the choice.


---

# Preserved invariant for when a producer is eventually connected

**Not implemented in `833efa1`; recorded now so it is not forgotten.**

> **Candidate intake must record the MECHANISM by which candidacy
> occurred, not merely the interpretation text.**

Future ancestry must distinguish at least:

    spontaneously self-nominated
    elicited during reflection
    substrate-extracted from cognition

Three candidates may carry **identical text** and still be different
experimental facts. This is the standing-provenance lesson again, one
level up: it is not enough to know what was interpreted, or even that
Maez interpreted it — the way it came to be a candidate is itself part
of what the record must not lose.

The `mechanism` field on `DerivationAncestry` is the place this lands.
`833efa1` deliberately leaves its vocabulary open, because fixing the
vocabulary would be the producer ruling that Phase 2B-A defers.

# Method rule earned in this lineage

> **Questions about structure require structural instruments.**

Substring search is useful for discovery. It is not proof of a call
edge, an authority path, a writer, or a consumer. Four times in this
lineage a substring instrument produced a false structural claim —
`store` and `dispatch` matched inside the module's own docstrings,
`audit_assistant_text` matched a call site 4,000 lines from the seam,
and `interpretation_candidate` matched an unrelated organ slot. Each was
replaced with an AST or line-ordering check.

# Prior-art excavation (in progress, read-only)

Before choosing a producer, `moment_assembly_diagnostic`'s existing
`interpretation_candidates` slot is being excavated:

> **Names are not anatomy. Before inventing a new organ, establish
> whether the body already has one.**

Second reason: the hardest unresolved Phase 2B question is **who decides
that some cognition counts as a derived interpretation.** If that slot
already answers it in some way, we need to know how before choosing
between harvesting and a dedicated reflective moment.

Still unruled, and deliberately:

- **harvesting** spontaneous interpretations from ordinary cognition —
  risks the substrate becoming a hidden editor deciding *this sentence
  counts as a lesson, that one does not*;
- **a dedicated reflective opportunity** — risks inducing the
  phenomenon, so that Maez derives something because it was asked for a
  lesson rather than because life produced one.

Both satisfy "Maez supplies the content" and have very different
experimental consequences. Discovery and suitability are separate
rulings: the excavation may not recommend adoption.
