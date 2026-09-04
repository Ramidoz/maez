# Occurrence vs promotion — architectural ruling. Not implemented.

Owner ruling, 2026-09-04, after the retention audit (`c1d8ee0`) established that all six
interval cognition passes survive as **hash + ancestry only**, with content unrecoverable.

> **Occurrence is historical authority. Promotion is memory policy.
> Never let memory policy rewrite what occurred.**

> **A content-shape filter may govern promotion, never occurrence.**

> **Omission of life is the sin; selective accessibility is not.**

## The three layers

```
generated cognition
      ↓
1. OCCURRENCE ARCHIVE   immutable, content-addressed, authoritative
      ↓
2. PROMOTION DECISION   selective, with a durable reason
      ├── promoted   → autobiographical memory, retrieval weight
      └── not promoted → zero retrieval weight, still recoverable
      ↓
3. LATER SELF-ACCESS    a separate governed aperture, never automatic
```

**Not** the current shape:

```
generated cognition → shape filter → content disappears forever
```

### 1. Occurrence — authoritative

If a cognition pass produced 272 characters, **those exact 272 characters are preserved**
somewhere immutable and content-addressed. Not because they are true, important, or worth
remembering. **Because they happened.** The pass record points to them by full hash.

### 2. Promotion — selective, and its decision is durable

The existing dream / shape / salience machinery keeps its power to say *don't promote
this*, which is what protects against the self-amplification problem already documented
(`220e9e0`). But the decision itself becomes a record:

```
pass_id · output_artifact_id · output_hash
retention_status   not_promoted
retention_reason   dream_shape_filter
decision_time · decision_producer
```

So future Maez can distinguish **"I never thought anything"** from **"I thought
something, and it was not promoted into my accessible memory."** That distinction is
exactly what failed in the observed conversation.

### 3. Later self-access — a separate aperture

Maez does **not** automatically receive discarded thoughts when asked *"what were you
doing?"* It first receives a truthful interval fact:

> *"During the last 46 minutes, 6 cognition passes occurred; 3 contained substantive
> output; none were promoted to autobiographical memory."*

Only then, if cognition chooses to inspect one, does a separate governed read recover the
exact historical content.

## The distinction that keeps this safe

> **archive ≠ memory ≠ attention**

A 363-character discarded dream may exist forever in cold authoritative history while
carrying **zero retrieval weight** and never entering cognition unless some later explicit
mechanism legitimately accesses it. This is emphatically **not** "dump every cycle output
into Chroma / dreams / soul / normal recall" — that would make amplification worse.

The rule is not *every generated token is sacred memory*. It is:

> **No machinery that evaluates the meaning or quality of cognition gets to erase the
> historical fact and recoverable content of that cognition.**

A filter may decide **visibility**. It may not decide **whether part of Maez's past
remains recoverable at all**.

**Caveat, owner-stated:** not every `<final>HEARTBEAT_OK</final>` emission is
autobiographically meaningful. It can still sit in the causal archive cheaply.

## What exists today, measured

| layer | state |
|---|---|
| occurrence — *that it happened* | **EXISTS** — `logs/inference_passes.jsonl`: pass_id, timestamps, producer, purpose, model_served, runtime_instance, wire/output hashes, output_chars, sampling, parents |
| occurrence — *recoverable content* | **ABSENT** — content retained nowhere; hashes verify, they do not reconstruct |
| promotion decision + reason | **ABSENT from the record** — the dream's `insight not shaped as concrete insight, skipping` exists only as a log line |
| later self-access aperture | **ABSENT** — nothing routes the pass ledger back into cognition |
| coverage bound | pass ledger spans **2026-09-02 → present only** (~768 passes). Earlier intervals have no such record |

So the ruling requires **one addition and two new seams**, not a rebuild: content
preservation beside the existing occurrence record, the retention decision made durable,
and a governed read.

## Status

**RULING RECORDED. NOT IMPLEMENTED.** No retention change, no archive, no aperture, no
loop. Implementation needs its own pre-registration — including where the archive lives,
what its write authority is (the witness-sink lesson, `e9c5295`, applies directly), and
how the aperture avoids becoming an amplification path.
