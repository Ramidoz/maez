# D6 — absent revision store: ANSWER and smallest repair. NOT IMPLEMENTED.

    Unknown ≠ absent.

## 1. The answer: no such evidence exists

**Nothing currently makes an absent revision store authoritative evidence of
zero revisions.** The current implementation treats `not path.exists()` as
`known_none` by analogy with the candidate store, and that analogy does not
hold. Established read-only:

| checked | finding |
|---|---|
| `logs/revision_ancestry.jsonl` | **does not exist** |
| ever tracked in git | **never** |
| armed in `_arm_live_witness_sinks` | **no** — the other five witness organs are; this one is not |
| flag / activation record / lifecycle marker in `revision_ancestry` | **none** |

So the file's absence is uninformative. "Never created" and "created and later
lost" are indistinguishable from it, which is exactly the case the doctrine
forbids collapsing.

### The nearest existing evidence, and why it is not enough

`revision_ancestry.record()` **has never had a caller in the repository's
history.** The module landed in exactly one commit (`8cd67e7`) and was never
modified; its only importer at HEAD is the reader added for this milestone.
(`_ra.record(` elsewhere is `root_ancestry`, a different module.)

That establishes the population is empty **by construction for this codebase** —
no deployed path could write a revision event. It is still **not** the evidence
the ruling requires, for two reasons:

1. It is evidence about **code**, not about the store. It cannot exclude an
   out-of-band write, nor a store written and then deleted.
2. It is an **audit-time** fact, not a per-lookup one. Delivery cannot consult
   "no writer has ever existed in git" at runtime, so it cannot drive the
   decision even if it were sufficient.

**A methodological note, because it nearly went the other way.** The first three
history searches returned empty and I almost reported "no writer ever existed"
on that basis. They were failing: `git log --all` aborts on a corrupt
`refs/codex/…` object, so every result was a broken command, not an absence.
The finding only stands because the instrument was re-validated against a string
known to be present. Absence from a trace is not absence of the thing.

## 2. Smallest repair

### RS1 — immediate, no new mechanism

`canonical_revision_lookup` stops treating a missing store as empty:

| state | standing |
|---|---|
| store unreadable / malformed | `unknown` |
| **store absent** | **`unknown`** (was `known_none`) |
| store present, zero rows for this artifact | see RS2 |
| store present, rows found | `known_present` |

`unknown` refuses, so this is fail-closed and correct on its own.

**Consequence, stated plainly:** with RS1 alone, `known_none` becomes
**unreachable** while the store does not exist, so Candidate Delivery would
refuse every delivery. That is the honest outcome of not being able to establish
standing — but it means RS1 alone does not make delivery usable.

### RS2 — making `known_none` reachable, reusing the existing arming mechanism

Five organs already use `set_live_sink`, armed by the daemon at startup:
occurrence archive, promotion decisions, candidate delivery, speaker-atomic
turns, pre-planner recognition, capability access. Revision ancestry is simply
absent from that list. The repair is to add it, so that the store's existence
becomes a fact the substrate asserts rather than an accident.

Two forms, smallest first:

| | form | `known_none` requires | cost |
|---|---|---|---|
| **RS2a** | arm the sink and **create the file** at arming | file exists **and** zero rows for the artifact | no new record format; one `touch` at arming |
| **RS2b** | arm the sink and write one **genesis line** — `{record: "genesis", runtime_instance_id, armed_at}` | genesis line present **and** zero revision rows | one new durable record |

Either way, a store that is lost reads as **absent ⇒ unknown ⇒ refuse**, which
is the required distinction.

**RS2b is recommended.** RS2a's empty file carries no provenance: it cannot say
when the organ became live, under which runtime instance, or distinguish an
arming from an unrelated `touch`. RS2b makes the store self-describing at the
cost of a single line, and gives a reader the organ's activation boundary — the
same thing the other witness sinks get from their arming log, but durable.

### Preserved by either form

- No historical row is edited; the store has none.
- The 17 delivery receipts remain **envelope transport witnessed; interpretation
  absent**.
- R10 semantics are untouched: `known_present` still requires the canonical
  envelope beside the unchanged original.

## 3. Ruling needed

RS1 is a three-line change to an existing function and introduces nothing new.
**RS2 adds a durable activation record and is therefore a new mechanism**, so it
is returned for ruling rather than implemented.

**Candidate Delivery remains OFF.**
