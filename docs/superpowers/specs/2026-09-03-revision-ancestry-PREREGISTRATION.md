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

---

# IMPLEMENTED 2026-09-03 — R1–R9 structurally closed, live witness honestly OPEN

`core/memory/revision_ancestry.py` · `tests/test_revision_ancestry.py` · **25 tests
green**, written before the module existed and watched to fail with
`ModuleNotFoundError` for the right reason.

| gate | result |
|---|---|
| R1 target immutability | PASS — target byte-identical after append |
| R2 causal identity | PASS — `8716d12c`, `8716d12c…`, `8716d12c...` and `""` all rejected; short hashes rejected |
| R3 plurality | PASS — the sink's first line is byte-identical after a second revision |
| R4 disagreement survives | PASS — `contradicts` and `qualifies` coexist on one target; no resolution key exists |
| R5 basis ancestry | PASS — missing basis renders `resolved=False`, never similarity-matched; non-parallel arrays rejected |
| R6 axis independence | PASS — both fixture directions, **plus an AST check** that no assignment derives either axis from the other |
| R7 non-resolving aperture | PASS — envelope keys are exactly `artifact · revisions · bases · coverage` |
| R8 no cognition | PASS — AST import audit; no `llm_client`, `brain_gateway`, `memory_manager`, `chromadb`, `focused_cognition`, `brain_loop`, `salience`; no rank/score/promote/adopt/believe-shaped function |
| R9 missing identity fails honestly | PASS — unknown target sets `target_resolved=False`, never silently authoritative |
| **R10 C1 inheritance** | **recorded as a future blocking invariant. Not implemented.** |

Also proven: `revision_id` is deterministic over the canonical body, the sink is one
JSON object per line, and **a revision event may itself be targeted by a later
revision** — so the revision system cannot become a hidden oracle.

## The live witness is NOT closed, and that is the correct outcome

The organic owner correction exists and its identity was recovered read-only:

```
basis candidate   8716d12c-9ba2-4988-b526-140000e42773
                  sha256 174080ebf3cc693b01d7a54bbe815da124a137556fca6f8952929b33376a05a4
                  383 chars
```

Self-authored overnight artifacts, ids and hashes recovered read-only so a future actor
need not repeat the archaeology. **No relation between them is asserted by anyone:**

```
89524a37-9c99-427e-9e16-9f268d043555   b487bfeb2757a0e5…
d7fce67a-26b3-43d8-a59b-1044dfc7e5ba   e05770cef76265f1…
a50db45d-ea18-4221-b80d-4c48a7c38d6c   a394f4eda3fa6adb…
43daab54-4352-4493-9d00-063dd52c06e4   8d9d30f29d509e96…
```

> **No existing producer can truthfully make the nomination under current authority.**

The permitted actors are the owner through an explicit surface action, a defect-finding
path with a human- or agent-authored finding, or Maez's own `self_retraction`. **None of
those surfaces exists** — this milestone built the anatomy, not the nomination path. For
me to select the target and the relation would be the substrate inventing the judgment,
which is the exact boundary the pre-registration forbids.

So the structural portion closes and **natural closure stays open**. Nothing was
manufactured and Maez's lived history was not altered to close a gate.

The owner's correction is **not** a replacement memory: it remains one historical
artifact, the earlier Maez statements remain others, and a revision event would only ever
link their later epistemic relationship.

## Floor, attributed rather than assumed

The `ancestry|memory|dream|provenance` selection shows **80 pre-existing failures**,
identical with this milestone's test file excluded, and this change adds only two new
files touching nothing existing. 71 of the 80 are one stale test double —
`'FakeMemory' object has no attribute 'format_for_prompt_with_receipt'` — drifted behind
the production interface. **Logged to the backlog, not chased**; it predates this work
and the admission rule does not admit it.

## Not built

No truth field of any kind. No overwrite, delete or suppression. No merged corrected
answer. No contradiction classifier, similarity inference or model call. No ranking,
promotion, belief update or identity adoption. No C1, recognition, delivery or
consequence.
