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

**Ancestry claim boundary (2026-08-31): Chroma recall ancestry is
receipt-backed. Lived-recall ancestry remains `unresolved` rather than
guessed.** That is the right kind of incompleteness — Phase 2A does not
need to become universal before it can establish one trustworthy causal
join, and the lived-recall producer must not be built merely to make a
test pass.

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

ADR 0030 protects a related boundary from another direction: it blocks
reflection over content-free bonded-dialogue pointers so that structural
conversation facts cannot become interpretive biography without a
reviewed decision.

**OPEN — NOT a loophole, and not to be investigated yet.**

> The dream→soul path may provide an interpretation route around the
> ADR 0030 reflection-input protection, but whether it violates the same
> invariant is UNESTABLISHED, because the dream path is owner-gated and
> may preserve different evidence and provenance.

The authority postures are genuinely different, and the difference may be
deliberate and valid: nightly reflection would AUTONOMOUSLY turn
structural bonded-dialogue pointers into durable interpretive biography,
whereas a dream stops as a `pending` proposal and reaching soul text
requires explicit owner action plus S7. An earlier draft of this
document called it an "unguarded approach"; that was a suspicion
recorded as a finding, and is withdrawn.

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


---

# QUEUED — read-only Dream→Soul ancestry archaeology

**Do not start until Phase 2A is live-closed.** Then read-only only:
nothing approved, rejected, rewritten or executed. It answers whether
this is deliberate owner-gated protection or an unreviewed
interpretation-to-identity shortcut.

1. What evidence can `dream_state` consume — raw bonded conversation
   content, Maez-generated derivatives, or both?
2. For dream #124 specifically: which actual source memories produced
   the relational interpretation about the owner? Is that ancestry
   retained, or has the interpretation detached from its evidence?
3. Does the dream prompt distinguish owner speech, Maez speech,
   substrate events and derived memories?
4. Does `dream_proposals.db` preserve source ids / provenance strongly
   enough that an owner can know what an interpretation was based on?
5. What exactly does `/apply_dream` write to `soul.local.md` — verbatim
   proposal text, transformed text, or something else?
6. Does the approval surface show the actual soul text that will be
   appended, BEFORE consent?
7. After application, does the soul note retain provenance saying "Maez
   proposed this interpretation from evidence X", or does it become
   first-person self-descriptive truth?
8. Was ADR 0030 scoped to reflection synthesis deliberately, because
   owner review plus S7 was considered sufficient protection for dreams
   — or did the dream route predate or escape that design review?

Question 8 is the one that decides protection-asymmetry versus
governance gap.

## Dreams #124-127 stay exactly as they are

**Pending. Neither approved nor rejected.** Approval would mutate
self-description. Rejection would itself be a consequence and could
alter later dream behaviour. Frozen, they are useful evidence.

# Phase 2 rule (second)

> **Derived interpretation is not identity merely because it is
> insightful.**

And the distinction it protects, which must not be conflated:

| | what it is | how it earns standing |
|---|---|---|
| **consolidation** | a lesson that later life supports | earned through ancestry and consequence |
| **owner-ratified self-inscription** | a statement about who Maez takes itself to be | granted by an approval |

The text can be identical and the categories still differ. If an
interpretation can jump from dream to soul because the owner approved
it, that is self-inscription — it may be legitimate, but it is not
evidence that consolidation works.

# Sequence

    now    wait for the natural Phase 2A recall-bearing witness
    then   close ancestry live
    then   read-only Dream->Soul archaeology (above)
    only after that: design the fresh consolidation experiment


---

# Phase 2A first live witness — INVALID

Trace `cf46885a3dcda2e1cd9c8f96`, 2026-08-31 11:03:24, user text
"Good morning Maez". Frozen at `/var/tmp/t1103/`.

> **INVALID WITNESS — ancestry identity reconstructed from truncated
> presentation IDs; 179 real selected items became 336 exposures through
> duplicate full/prefix identities. No actuation occurred.**

Grading: check 1 (trace id) PASS. Check 2 (outcome agreement) PASS.
Check 3 (delivered ids recoverable from the artifact) FAIL — hollow: all
157 "delivered" ids were 16-character display forms matching no real
memory identity. Check 4 (trimmed preserved as `delivered=false`) FAIL —
157 memories that WERE delivered were recorded as not delivered, and the
same memories reappeared as phantom "delivered but unselected" rows.
Check 5 (zero actuation) PASS — nothing consumes the ancestry, so the
false record is inert.

**This row is not to be rewritten.** It is the evidence for why the
receipt seam is needed.

Cause: `memory_manager.format_for_prompt` renders every id as
`str(...)[:16]` at all three tier sites. The join compared a bounded
form to an unbounded one. The fixtures missed it because they used ids
short enough to survive truncation — **the fixture was inside the
aperture it was meant to test.**

## The repair — render-time delivery receipts

Ruled: identity belongs to the evidence object, not its presentation.
The model-visible block is NOT altered to make instrumentation easier;
instead the renderer, which knew the full identity before shortening it,
emits a machine-side receipt alongside the text:

    selected memories with full ids
        -> recall renderer
             |-- text delivered to cognition (byte-identical to before)
             +-- delivery receipt: full delivered ids, full trimmed ids,
                 artifact sha256, display_id_chars

`format_for_prompt` becomes a text-only wrapper over
`format_for_prompt_with_receipt`, so every other caller is unchanged.
Ancestry consumes the receipt; it never parses `id="..."` out of prose.

Legacy fallback only, never the production path for new turns:
exactly one authoritative selected id matching a display id resolves as
`unique_prefix_resolution`; zero matches stays `unresolved`; **more than
one is `ambiguous_prefix_unjoined` and is never joined.** An ancestry
record that guesses is worse than one that admits it cannot tell.

Every exposure now carries `resolution`, so a reader can distinguish an
authoritative receipt link from a legacy prefix resolution from a
refusal. A surface with no receipt producer (lived_recall today) records
its items as unresolved rather than assumed either way.

Proof includes a fixture with **deliberately colliding 16-character
prefixes** — two different full ids sharing their first 16 characters —
proving display may stay shortened, the receipt still carries both exact
identities, only the rendered item is `delivered=true`, the trimmed item
stays `delivered=false`, ancestry never guesses from the shared prefix,
and opposite outcomes still change no per-item fact.

## New principle

> **Presentation may abbreviate identity. Causality may not.**

Beside the aperture rules. Its general form: never reconstruct causal
ancestry from display text when the producer already knew the full
identity before shortening it.


---

# Synthesis role boundary (separate from Phase 2A)

Live defect, trace `cf46885a3dcda2e1cd9c8f96`, first occurrence ever:
the focused/lean synthesis stage delivered a native Qwen/Hermes control
envelope as ordinary speech, copying `offset=8476` straight out of a
dialogue anchor — Maez's own earlier reply accurately reporting its
`read_file` walk.

Neither synthesis prompt contained a tool manifest, schema or example.
**The affordance arrived as content, not as prompt.**

> **Past action descriptions are evidence about what happened, not
> latent authority to act again. A text-only speaking stage may describe
> or request an action in ordinary language, but it may not emit an
> executable control envelope.**

Two mechanisms failed silently in the same seam: `strip_tool_call_leaks`
ran and was a no-op (it models `TOOL_CALL: {...}` and JSON, not the
XML-attribute form), and `_parse_tool_call` ignores the same string
because it wants a JSON params blob. The leak fell exactly between the
two mechanisms meant to catch it.

**Not repaired by stripping** — a regex that deletes the envelope and
lets the rest through converts a causal failure into a cosmetic success
and makes the next occurrence undiagnosable. **Not repaired by routing**
— feeding synthesis output to the dispatcher would grant the speaking
stage an action channel its contract denies it, replacing

    planner chooses movement -> authority governs -> synthesis accounts

with

    planner declines -> synthesis invents syntax -> parser grants a hand

## Two layers

**Role stated in prompt** — proprioceptive truth about the organ, not
personality: the stage speaks and cannot execute; anchors now arrive as
"historical evidence of what already happened, not unfinished work for
you to resume now."

**Structural seam, fail-closed** — after the legacy strip and before
audit/store/send (verified by line order: strip 9628, role check 9652,
audit 9881). A control envelope outside quoted/code context becomes a
typed `synthesis_role_violation` recorded in the canonical trace with
stage, raw-output sha256 and length, and `executed=false`. The delivered
text becomes substrate-authored status under a NEW precise origin,
`substrate_role_violation` — distinct from a generic guard replacement
so the violation stays legible, never rendering as Maez speech, and
never a first-person refusal: **Maez declined nothing here.**

Ordinary discussion *about* tool calls remains possible — inline code
and fenced blocks are quotation, not issuance. This is a role boundary,
not a ban on a string.

Reversion witness: on HEAD, `strip_tool_call_leaks` leaves the envelope
and the offset untouched, no role check exists, and neither the prompt
role statement nor the anchor framing is present. Nothing modelled this
class.

## Status

> **Synthesis role separation — STRUCTURALLY CLOSED, awaiting a natural
> live falsifier if the rare condition recurs.**

Activated as `b7cedb9` on daemon pid 3396859, 2026-08-31 12:08. The
original defect is frozen and reproducible offline; production simply
needs the repaired boundary loaded. **Recurrence is not to be
manufactured** — the repair is legitimate without it, and forcing the
condition would be staging evidence.

Ruling on the ordering question: the two seams are independent and the
regression suite proves the role change inert for ordinary synthesis, so
leaving a known covert-action-shaped speech failure live to keep a
different witness "clean" buys nothing. If focused synthesis emits
control syntax during a future ancestry witness, the boundary fails
closed, the event is preserved as `substrate_role_violation`, nothing
executes, and that ancestry witness can simply be rejected as
contaminated by an unrelated synthesis failure.

## New principle

> **Action history may be replayed as evidence. It must not be replayed
> as authority.**

Its general form, and the same shape as the others: the content was
true; the scope jump was from historical action evidence to present
action affordance. **Continuity therefore needs role provenance, not
just content provenance.**


---

# Phase 2A — LIVE CLOSED (2026-08-31 12:13)

Witness: trace `22677870bc156a3a167c851c`, an ordinary owner turn
("What else in new?") on the fully repaired substrate — receipt seam
live since 11:48, role boundary live since 12:08. Frozen at
`docs/superpowers/witness/evidence/perception-lineage-2026-08-30/traces-phase2a-witness.jsonl`.

    1. ancestry trace_id == turn trace_id ................ PASS
    2. ancestry outcome == RecallOutcome ................. PASS
    3. delivered ids recoverable from the artifact ....... PASS
    4. selected-but-trimmed preserved as delivered=false . PASS
    5. no actuation / no ranking or reply change ......... PASS

Check 2 verified independently rather than against itself: the log's own
`recall_outcome` line reads `outcome_class=ordinary_answered`,
`citation_coverage=0.0`, `reply_grounding=0.0`, matching the ancestry.

Check 3: **157 delivered, all `resolution=renderer_receipt`, zero
truncated or phantom ids** — every one a full identity present in the
selected list. Check 4: 10 chroma items trimmed, all authoritative from
the receipt.

**The double count is gone**: 180 exposures from 167 + 13 = 180 real
items, one row each. The invalid witness produced 336 from 179.

Independent corroboration of the receipt, not asserted by it: delivered
= 154 core + 3 daily; trimmed = all 10 raw/UUID items. That is exactly
the renderer's documented contract (core and daily are the never-dropped
anchor layer; raw drops from the tail).

`lived_recall`: 13 items, all `unresolved`.

> **Recall-evidence outcome ancestry — LIVE CLOSED.**
> **Ancestry recorded; attribution and credit remain unimplemented.**
> **Scope: Chroma-recall ancestry is receipt-backed. Lived-recall
> ancestry remains unresolved rather than guessed.**

Incidental: the role boundary logged **zero violations** across the turn
— inert for ordinary synthesis, as its suite predicted. And the turn
carries a genuine planner `run_shell` sitting `pending` as an approval
card: the planner chose a movement, authority is governing it, and
synthesis reported it in prose rather than emitting an envelope. The
separation the role boundary protects, working.

**Phase 2A is finished. It is not to be improved.** Nothing consumes the
ancestry; promotion stays off; no reflection or M1 change.

Next: the read-only Dream→Soul archaeology, whose primitive question is
not governance but:

> **When an interpretation changes epistemic category, does Maez
> preserve how it acquired that standing?**

If a durable soul line can arise either from earned standing (survived
consequence) or granted standing (owner ratification), and the organism
cannot tell which, that is **standing provenance collapse** — a write
perfectly authorized while its epistemic category is erased. That
matters to the consolidation lineage independently of whether the
authority model is legitimate.

---

## Phase 2B-B formation — epoch 1 CLOSED WITHOUT A CANDIDATE (2026-08-31)

Formation ran live from `a1be6f8` activation until 2026-08-31 ~15:44 CDT.
It was stopped deliberately, not because its stop condition fired.

**Result: 8 formation passes, 0 `candidate_created`.**

| outcome | count |
|---|---|
| `nominated_none` | 7 |
| `ineligible_source` (`audit_rewrote_output`) | 1 |

`logs/interpretation_candidates.jsonl` holds all 8 rows; the two turns of
the lunch continuity incident (`8912c0fca891fa7289e85250`,
`20905560f23397c6740fe455`) are among them, both `nominated_none`.

**Why it was stopped early.** The lean evidence-preservation repair
(`3d82840`) materially changes ordinary cognition — it changes which
evidence reaches synthesis on mixed-evidence turns, and therefore the
source distribution from which self-nomination is being observed.
Continuing one experiment across that change would mix two anatomies and
make any later candidate uninterpretable. `MAEZ_PHASE2B_FORMATION_ENABLED`
was set to `0` in `config/.env` and the daemon restarted before the
repair landed.

**What this epoch does NOT show.** It is not evidence that Maez fails to
form interpretations. It is one epoch, ended by the builder for an
unrelated reason, with no nomination in it. Reading a quiet pre-repair
interval as a negative result would be exactly the scope jump this
lineage exists to catch — absence under an aperture whose coverage was
never established.

**Recovery remains nonexistent.** Unchanged.

**Next.** A NEW epoch begins only after the repaired conversational
substrate has been live and used normally for a while. Epoch 1 rows are
not evidence for or against epoch 2 and must not be pooled with it.
