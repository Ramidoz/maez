# Milestone 3 — Append-only revision ancestry. PRE-REGISTRATION. Not implemented.

Written 2026-09-03 after Milestone 2 closed (`ff98c1a`). **No code exists.** This is a
structural provenance milestone, not a behavioural experiment.

> **A later correction or revision may change how an old artifact should be regarded
> without changing, deleting, or rewriting what historically happened.**

> **Revision changes the standing of history; it does not change history.**

## Why this must precede C1

Suppose Maez recorded *"It is 5:00 AM."* and later evidence established that this was
unsupported. Years on, a subtle situation evokes that moment. Retrieval must not hand
cognition only:

```
"It is 5:00 AM."
```

and the substrate must not rewrite the past into:

```
"It wasn't 5:00 AM."
```

Maez must be able to encounter **what it originally said · what later challenged it ·
why that challenge exists**. Without this, recognition would merely make old mistakes
easier to recall.

## 1. Exact schema

```python
@dataclass(frozen=True)
class RevisionEvent:
    revision_id:          str            # sha256 over the canonical event body
    target_artifact_id:   str            # FULL id — never a display abbreviation
    target_content_hash:  str            # sha256 of the target's content as seen
    relation_to_target:   str            # enum, actor-selected
    revision_origin:      str            # enum, actor-selected
    basis_artifact_ids:   tuple[str,...] # FULL ids
    basis_content_hashes: tuple[str,...] # parallel to ids, same length
    actor:                str            # producer identity that authored the event
    created_at:           str            # ISO-8601 with offset
    note:                 str = ""       # actor free text; substrate NEVER parses it
    target_resolved:      bool = False   # did the target id resolve to a real artifact
    basis_resolved:       tuple[bool,...] = ()   # parallel to basis ids
```

```
RELATION_TO_TARGET = contradicts | qualifies | narrows | supersedes | retracted | other
REVISION_ORIGIN    = owner_correction | sensor_evidence | substrate_defect_finding
                   | self_retraction | other
```

### The two axes are orthogonal and neither determines truth

| axis | question it answers |
|---|---|
| `relation_to_target` | *what relationship does this revision claim to the old artifact?* |
| `revision_origin` | *where did this revision arise from?* |

Explicitly:

- `owner_correction` **does not** mean true.
- `sensor_evidence` **does not** automatically win.
- `substrate_defect_finding` **does not** mean the substrate was causally responsible —
  **causal responsibility remains a separate coordinate**, the distinction already earned
  as *epistemic status and causal responsibility are different coordinates*.

A revision event is itself an artifact and **may be targeted by later revisions**; ids
are opaque, so this needs no special case.

## 2. Storage and append semantics

```
logs/revision_ancestry.jsonl        append-only, one JSON object per line
core/memory/revision_ancestry.py    record(event, *, sink_path=None) -> bool
                                    read_all(*, sink_path=None) -> list[dict]
```

House style matches `core/memory/root_ancestry.py`. **Never rewritten, never compacted,
never deduplicated, never reordered.** Line order is arrival order and carries **no
authority** — a reader may not treat later lines as winning.

## 3. Producer boundaries — anatomy, not judgment

> **Hardcode the revision anatomy, not the revision judgment.**

**The substrate validates:** id presence and full length, hash format and match, enum
membership, basis array parity, resolvability of target and bases, and schema shape.

**The substrate never:** reads two memories and decides they contradict; infers
`relation_to_target` from similarity, embedding distance, or a model call; nominates a
revision on its own; or upgrades/downgrades anything.

An **actor** explicitly creates the event and selects both axis values. Initial permitted
actors: the owner through an explicit surface action; a defect-finding path where a human
or agent authored the finding; Maez's own `self_retraction`. Every one supplies the
relation explicitly — there is no default and no inference.

## 4. Read aperture — non-resolving by construction

```python
revision_envelope(artifact_id) -> {
    "artifact":  <original, byte-identical>,
    "revisions": [<RevisionEvent>, ...],       # arrival order, no authority implied
    "bases":     {revision_id: [<basis artifacts or explicit unresolved>]},
    "coverage":  "complete" | "partial",
}
```

The aperture returns **no** composed field. There is no `corrected_text`, no
`current_truth`, no winner, no ranking, no count-based summary that could read as a vote.

## 5. Gates R1–R10

| gate | check |
|---|---|
| **R1** target immutability | appending a revision leaves the original artifact **byte-identical**; assert content hash before and after |
| **R2** causal identity | full ids and hashes only. A truncated/display id is **rejected**, never accepted and expanded |
| **R3** plurality | two revisions target one artifact; adding B leaves A byte-identical in the sink |
| **R4** disagreement survives | `contradicts` and `qualifies` on the same target coexist; no latest-wins, no resolution field appears anywhere |
| **R5** basis ancestry | every basis is mechanically attributable to a real artifact; a missing basis renders **`unresolved`**, never similarity-matched |
| **R6** axis independence | fixtures prove *same relation / different origin* and *same origin / different relation*; an AST check proves no code path derives either field from the other |
| **R7** non-resolving aperture | the envelope's keys are exactly the four above; a test asserts no composed-truth key can appear |
| **R8** no cognition | AST + import audit: no model call, no ranking, no promotion, no memory write, no belief update, no identity adoption reachable from this module |
| **R9** missing identity fails honestly | unknown target or basis id sets `*_resolved=False` and is recorded as such; it must **not** create a dangling authoritative revision |
| **R10** C1 inheritance | recorded now as a **future blocking invariant**, not implemented: *once C1 delivers historical candidates to cognition, an artifact with known revision ancestry may not be delivered as a pristine standalone claim while its revision envelope is silently omitted.* |

### The representation rule C1 will inherit

```
historical artifact          NOT        corrected historical artifact
    ↓
revision A · revision B · revision C
```

Maez confronts the historical claim **and** what subsequently happened to it. The
substrate does not settle the dispute on Maez's behalf.

## 6. Witness plan

**Structural witness (fixtures):** R1–R9 above, on synthetic artifacts in an isolated
sink. No lived store touched.

**Live witness — a natural one already exists, and nothing needs manufacturing.** A
read-only search found an organic owner correction in the raw store:

```
artifact 8716d12c-9ba2-4988-b526-140000e42773
"the owner (telegram_surface): Hey sorry Maez. I actually came back from the gym
 and fell asleep. Just woke up. Morning!"
```

The owner said this spontaneously on 2026-09-03. It stands in a real relation to Maez's
overnight self-authored records (*"you've been up for a long time"*, *"since you're
finally up after that long night"*), which is exactly the shape this milestone exists to
represent.

**Discipline, held:** no owner correction will be manufactured and Maez's lived history
will not be altered to close a gate. If the natural candidate turns out unsuitable on
inspection, the structural portion closes and **the live witness stays honestly open**.

**The 5:00 AM material may be used only as read-only archaeology**, and these two must
not be collapsed:

> *"the claim was contradicted"* — this milestone.
> *"why the claim was generated"* — Milestone 2, already closed and separately recorded.

## 7. Explicit non-goals

Not built, not implied, not prepared for:

- any truth field — **no** `truth=false`, `invalid=true`, `current_truth`,
  `latest_revision_wins`, `canonical_corrected_text`
- overwriting, deleting, suppressing or hiding a target
- merging revisions into a single corrected answer
- a contradiction classifier, similarity-based relation inference, or any model call
- ranking, salience, promotion, belief update, or identity adoption
- C1, recognition, delivery, or consequence — none of which this milestone begins

## Falsifiers

The milestone **fails** if any of these is possible: original content changes when
revised · a later revision erases an earlier one · newest automatically wins · origin
automatically establishes truth · relation is inferred from semantic similarity by the
substrate · missing ancestry is silently guessed · a revision becomes a replacement
biography · causal identity uses truncated ids · revision origin is mistaken for causal
responsibility.

---

**Status: PRE-REGISTERED. NOT IMPLEMENTED. Awaiting authorisation.**
