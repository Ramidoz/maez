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

## Hypothesis

> **Repeated lived consequences can produce durable, cue-recoverable
> competence without humans writing the lesson into Maez.**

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
