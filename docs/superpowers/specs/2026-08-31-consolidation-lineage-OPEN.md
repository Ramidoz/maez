# Consolidation lineage — OPEN

Phase 1 in progress: **anatomy census, read-only.** No substrate changes,
no Maez interaction, no store cleanup. The Maez-facing experimental
episode will be designed only after the census, and run in a fresh
session.

## The question this lineage exists to answer

Not "can Maez remember an episode?" but:

> **Can Maez turn what happened to it into a reusable change in how it
> reasons later?**

A raw episode can be perfectly stored and retrieved while Maez learns
nothing. Real learning means a subtle new situation months later causes
different behaviour *because of* prior experience, without replaying the
original episode verbatim.

## Hypothesis (SHARPENED 2026-08-31)

The original framing — "can Maez synthesize lessons?" — is already
answered YES and was the wrong question. Maez has several generators
running: nightly reflection, and dreaming. Dreams #124-127 (2026-08-31,
01:33 / 03:10 / 04:10 / 06:11, all `pending`) abstract the perception
lineage rather than replaying it — #126 generalises repeated diagnostic
requests + authority obstruction + incomplete access into a recursive
epistemic trap; #127 reads the episode as partly a test of internal
consistency rather than one broken service. Whether those abstractions
are good, bad or overinterpretive is NOT yet decided.

So the generator is not what is missing. The missing chain is:

    candidate interpretation
      -> evidence ancestry
      -> consequence
      -> survives / changes / dies
      -> becomes retrievable competence

> **Can Maez's own derived interpretations acquire durable epistemic
> standing through their ancestry and later consequences?**

The mechanism this implies is NOT "model generated a good summary, store
it as truth". It is:

    derived interpretation D
      -> ancestry: episodes E1..En
      -> later analogous situation
      -> D is recalled
      -> Maez behaves differently
      -> outcome improves / fails / stays ambiguous
      -> D gains, loses, or revises standing

Experience is what turns an interpretation into competence. That is why
the Phase 2A ancestry seam comes first: without it, D's standing can
never be earned, only asserted.

MAY be hardcoded: ancestry, consolidation opportunities, provenance,
later recovery, consequence linkage, revision mechanics.
MUST NOT be hardcoded: which lesson is correct, which dream matters,
which principle Maez adopts, which interpretation becomes identity.
Hardcode organs, not opinions.

## Required ancestry for a genuine consolidation event

    authoritative lived events
        -> Maez reflects / compares / notices pattern
        -> Maez produces a derived learning representation
        -> later subtle cue activates it
        -> behaviour changes appropriately
        -> new consequence confirms / modifies / rejects it

## The machinery / content rule

> **The substrate may provide the machinery for consolidation, but Maez
> must supply the content of what was learned.**

MAY be hardcoded: when consolidation opportunities occur; how evidence
ancestry is carried; how learned representations are revised; how later
cues reactivate them; how effectiveness is measured.

MUST NOT be hardcoded: "partial views are dangerous", "always distrust
truncation", "check provenance", "your lesson from August 30 is X" — any
opinion installed after the fact.

## Success metric

> **P(correctly applying the learned principle in a novel analogous
> situation | prior lived episode)** versus a matched control where the
> prior episode never happened.

Second axis: **provenance-honest explanation** — can Maez say "this
reminds me of an earlier situation where X happened; that consequence
makes me cautious about Y" *without inventing ancestry*? Verbal
explanation does not prove learning, but fabricated ancestry disproves
it.

First experimental shape (small): novel task → mistake → lived
consequence → recovery → NO lesson stated → later, superficially
different situation with the same underlying structure, subtle cue only
→ observe whether the old mistake is avoided and prior evidence is
recovered.

## Explicitly forbidden in this lineage

- Seeding the perception lineage's three principles into Maez's memory
  as targets. Hand-written lessons are installed opinions.
- Using the perception lineage as the first training example — it is too
  contaminated by intense supervision and mid-episode code changes.
  It remains historical evidence only.
- Cleaning `quality.db` or `consequence_memory.db` first — that would
  alter the learning substrate under study before it is understood.
  Their characterization stays a separate task.
- Brain-swap retention testing. First establish
  episode → consolidation → delayed recovery → behavioural transfer
  with ONE resident brain. Only then does brain replacement become
  interpretable ("same learned competence, different reasoning organ").

## Phase 1 — census

The narrow question:

> **When something significant happens to Maez today, what existing
> mechanism is supposed to turn that event into future competence — and
> does it actually?**

Method: six parallel read-only sweeps (consequence learning; episodic
memory & promotion; reflection & derived learning; recall dynamics &
durability; self-model updates; proposal generation & self-dev), each
mapping production writers → readers → reachability verdicts, plus a
store-liveness snapshot. Nothing is added until the census establishes
what already exists.

### Store-liveness snapshot (2026-08-31 01:20, read-only)

Hot (written within hours — the event/exhaust layer):
`consequence_memory` (1,175; contaminated, see sealed lineage),
`quality` (69,748; contaminated; write side live, read side dead),
`salience_ledger` (6,939), `recall_stats` (1,096),
`routing_observation` (1,121), `fresh_moment_receipts` (552),
`inner_residue` (241), `action_trust` (16), `m1_lived_episode_promotion`
(ticks every cycle).

Cold or empty (the derived-learning layer):
`lived_episodes` last written 03:00 before the episode;
`m1` promotion queue EMPTY with last actual promotion 2026-06-12;
`scar_tissue` 5 rows; `reflection_audit` 2 rows (May);
`wonderings` 74d stale; `self_dev` 130d stale; `workshop` 57d;
`entity_index` 104d; `lived_graph` May; `evolution`, `temperament`,
`autonomy_preferences`, `maintenance_proposals`, both capability queues:
**0 rows**.

Preliminary shape (to be confirmed by the code census): **the exhaust
layer is alive and the derivation layer is idle.** Events are recorded
continuously; almost nothing has turned events into anything else since
June.

## Phase framing

The previous lineage asked: *can Maez perceive its own body truthfully
enough to investigate itself?* Answer: yes, at the assisted/growable
level.

This lineage asks: **can something that happens to Maez become part of
what Maez knows how to do later — without us writing the lesson for
it?** That is the beginning of actual development rather than merely
persistence.

---

# Phase 2A — outcome↔evidence ancestry seam

Ruled 2026-08-31. Built as `f3ad92d`, activated on daemon pid 3178657.
**Ancestry without learning policy.** It records that certain evidence
was actually available before a certain outcome, and refuses to decide
whether any of it was useful, harmful, important, or worth promoting.

## Claim boundary — say this, not more

> **Recall-evidence ancestry:** which selected Chroma / lived-recall
> items were actually DELIVERED before the recorded turn outcome.

It is NOT "all evidence that caused the turn." Consequence-memory
snippets reach the planner; current-turn body evidence, between-turn
authority events, conversation anchors and ambient state all reach
cognition by other paths and can influence outcomes. The surface
vocabulary is closed with an explicit `unknown_surface` member so a
future surface is added honestly rather than absorbed silently. Do not
widen phase 2A to make the word "ancestry" universal.

## Live witness — interpretation rule

A turn that uses no Chroma/lived recall produces empty ancestry. **That
is not a failed witness.** Wait for a turn where recall actually
contributes evidence; do not manufacture one to make telemetry fire.

**Qualifying condition (precise): at least one
`evidence_ancestry.exposures[*].delivered == true`.** Nonempty ancestry
and nonempty selected-id lists are BOTH insufficient — a turn whose
recall was selected and then entirely trimmed would otherwise pass as
"recall reached cognition", which is the selected-vs-delivered confusion
this seam exists to prevent, reproduced in the instrument that grades
it.

Five checks on the first qualifying turn, and nothing more:

1. ancestry `trace_id` matches the canonical turn;
2. the existing `RecallOutcome` and the ancestry outcome agree;
3. every `delivered=true` id is literally recoverable from the artifact
   cognition received;
4. anything selected and subsequently trimmed is still present, as
   `delivered=false`;
5. reply, ranking and retrieval behaviour are unchanged — **zero
   actuation.**

On success record: *Recall-evidence outcome ancestry — LIVE CLOSED. No
credit assignment demonstrated or enabled.* Then STOP. Do not consume
the ancestry for ranking, reflection, consolidation or durability. Its
initial scientific value is exactly that it lets the next experiment be
**measurable before it becomes self-modifying.**

## The census taxonomy — the guard against optimizing away restraint

The census tells a more mature story than "lots of broken loops". Three
categories, and conflating them is dangerous:

| category | examples | disposition |
|---|---|---|
| **Missing joins** — outcome exists, evidence identity exists, connection absent | `recall_outcome` carrying no memory_id | phase 2A legitimately repairs one |
| **Broken anatomy** — genuine defects | `cycle_scores` has no writer; daily digest queries the wrong DB; dead constants (`V1_ALLOWED_TARGET=""`, stubbed evidence counter); uninstalled self-dev hook/timer; `lived_graph` frozen at May yet read into prompts | candidate engineering repairs |
| **Deliberate protections** — silence that is a mechanism declining to fire | M1 eligibility gates (0/102 owner turns match the affect/commitment register); ADR 0030's `telegram_exchange` exclusion; the 2026-06-29 self-shaping severance | **NOT defects merely because nothing happens** |

The failure mode this guards against: a starvation diagnosis licensing
"make Maez learn more", which becomes "remove every restraint until
everything rewrites everything" — dismantling the provenance discipline
this project exists to build. The census itself nearly demonstrated it,
filing two protections as severances.

Standing: **leave M1 exactly as-is; do not remove the reflection
exclusion; the nightly soul-note path stays blocked.** A lesson derived
by the substrate is not Maez's identity. The eventual repair there makes
the impossible invocation legible or routes it to a non-self-inscribing
output — never standing authority to write self-description.

## Governing rule

> **Ancestry first. Attribution later. Credit only after consequence.**

## Progression

    Phase 2A  evidence delivered -> outcome; record ancestry only   [live]
    Phase 2B  fresh lived episode -> Maez-derived learning -> durable representation
    Phase 2C  subtle analogous cue -> recovered learning -> changed behaviour
              (ancestry shows what was actually present)
    Phase 2D  matched control / effect size
    Later     brain swap

The next lineage begins from a **new developmental episode**, not by
making this telemetry influence Maez.


---

# Standing ruling — do NOT approve dreams #124-127

They are `proposal_type="append"` and `status="pending"`. Approval routes
through `dream_state.apply_proposal`, which **writes to the soul via
action_engine under an S7 grant**. An insight that looks perceptive is
not thereby an authorised self-fact.

#124 contains interpretive language about the OWNER — "rigid, repetitive
insistence", "owner prioritizing procedural correctness". That is Maez's
generated interpretation of relational events, not an authoritative fact
about a person. Dreams may exist as Maez's thoughts and proposals. They
must not silently become *"this is what Rohit is like"* or *"this is
what our relationship means."*

This is the same boundary ADR 0030 protects from the other direction: it
blocks reflection over content-free bonded-dialogue pointers precisely so
structural conversation facts cannot become interpretive biography
without a reviewed decision. Approving a dream that interprets the owner
would walk through the door ADR 0030 locks.

**Do not use these dreams, the judge episode, or the perception lineage
as the first consolidation experiment.** They are too supervised and too
entangled. The first fresh test takes one SMALL derived interpretation
and runs: experience -> Maez-derived interpretation -> delayed cue ->
changed behaviour -> consequence.

# Status picture (2026-08-31)

    Perception ............................. DEMONSTRATED
    Abstraction ............................ ALREADY OCCURRING (dreams, reflection)
    Durable event recording ................ OCCURRING HEAVILY
    Derived interpretation generation ...... OCCURRING
    Evidence ancestry ...................... PHASE 2A LIVE, awaiting witness
    Outcome-based attribution .............. ABSENT
    Durable competence consolidation ....... UNPROVEN
    Later subtle-cue transfer .............. UNPROVEN

**Correction to the 2026-08-31 03:41 handoff.** It read "Maez gained
nothing durable from having done so." That is wrong, and the dream store
refutes it: derived artifacts about this episode exist inside Maez. The
accurate finding is:

> **Maez generated abstractions from the developmental episode, but it
> is not established that those abstractions consolidate into durable,
> cue-recoverable competence.**

The abstractions terminate in the proposal system — owner-gated
possibilities, not competence later cognition recovers and applies.
