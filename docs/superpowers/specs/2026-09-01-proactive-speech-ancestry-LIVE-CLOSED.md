# Proactive speech ancestry — LIVE CLOSED

Repairs live: `bf6ff51` (intent record) + `7d15354` (autobiographical
provenance), activated 2026-09-01 22:59:57 CDT, pid 3662330.
**Nothing is closed. No quality judgement until the provenance witness passes.**

> **Transformation does not erase authorship, but authorship does not erase
> transformation.** `model_rewritten` is exactly that middle state.

## Stage 1 — provenance witness only

The next natural autonomous mouth event is frozen and graded on the
generated → chosen → delivered → remembered chain **and nothing else**. Whether
the thought was interesting, repetitive, trivial or recency-dominated is
explicitly **not** in scope for this witness.

### If UNTOUCHED

- full draft == chosen text == delivered text == stored document
- `delivered_text_origin = model_output`
- `audit_transformed = false`
- `proactive_candidate_id` and `speech_transition_id` reconcile across both records

### If PARTIALLY TRANSFORMED

- the full generated/chosen draft is preserved in the transition record
- post-audit text == actually delivered text == stored document
- `delivered_text_origin = model_rewritten`
- `audit_transformed = true`
- candidate id and transition id reconcile across both records
- **the unsaid draft text appears nowhere in ordinary memory or dialogue history**

### If SUPPRESSED

- generated/chosen intent exists in the research transition record
- delivery state says `suppressed`
- **no autobiographical speech row exists**

### Closure, if it passes

> **Proactive speech ancestry — LIVE CLOSED.**
> Generated/chosen intent, substrate transformation, delivered speech, and
> autobiographical record remain distinguishable and joinable.

## Stage 2 — only after Stage 1 closes

Pre-registered question, so a pile of drafts cannot quietly become impressions:

> **What causes Maez to decide that something is worth saying unsolicited?**

Not *"are Maez's proactive thoughts good?"*

**Judge chosen drafts, not delivered remnants.** The two possible findings imply
entirely different organs:

| finding | implicated organ |
|---|---|
| chosen drafts are rich cross-context thoughts, but the audit systematically leaves banal fragments | the audit / mouth |
| chosen drafts themselves mostly echo whatever happened five minutes ago | salience / recency weighting |

Batch size: **five natural `decision=speak` events** before interpreting anything
— enough that one fried-rice event cannot dominate the story, and explicitly not
a statistical conclusion.

### A gap to close BEFORE the batch, not now

Stage 2 requires, per event: age of the newest context item, context
identities/types, the complete chosen draft, the decision, the audit
transformation, the delivered artifact, and whether the delivered message
substantially resembles the immediately preceding conversational topic.

The transition record currently captures **only `context_aperture={"window_size": N}`**.
The richer context facts (`newest_ts`, `oldest_ts`, `row_ids`) exist today only
in the `proactive_opinion … stage=window` **log line**, and those logs rotate —
which has already blinded one watcher in this session.

So the batch would be joinable only through a decaying artifact. **This gap is
recorded, not silently patched:** the owner's standing instruction is to change
nothing about Maez right now, and closing it means touching the proactive path
again. It should be closed after the Stage 1 witness and before the five-event
batch begins.

## Independence of the other arcs

- **Support-gate authorship witness** (`e7a6d09`) is pending and independent. If
  it fires first, grade that repair; it is **not** one of the proactive samples.
- **C0** keeps running and keeps selecting and delivering nothing. Its
  accumulating census receipts must not become C1 progress by inertia.
- **No C1 design.** Phase 2B is about what Maez formed, what reached cognition,
  and whose content it was — and two separate paths were just found collapsing
  exactly those distinctions.

## Three records, never forced to agree

```
intent          logs/proactive_speech_transitions.jsonl   generated + chosen, full draft
delivery        the send path                              what crossed the mouth
autobiography   raw memory row                             what Maez can later encounter
```

They may point to identical text when nothing was transformed. They must not be
built so they always pretend to.


---

# Attempt 1 — 2026-09-01 04:26 UTC — INCOMPLETE, does not close

First speech-transition record written under the repair:

```
transition_id   st_485b483d64a235b2
candidate_id    1da0d7e3a18c45b1     cycle 50
decision        nothing              delivery  suppressed
delivery_reason model_declined_to_speak
draft_text      "NOTHING"            draft_chars 7
audit_ran       False
final_text      ""                   final_origin ""
context         {"window_size": 20}
```

## What it proves

- the record fires at the **decline** terminal and captures the model's literal
  output rather than inventing a thought;
- **no autobiographical speech row was created.** Verified two ways: no
  `proactive_opinion` row exists in the 23:2x CDT window, and the newest such row
  in the whole store is still `2026-09-01T03:24:37` — the **pre-repair**
  fried-rice row. Nothing has been stored by this path since the repair landed.

## Why it cannot close the witness

This is a **fourth branch the pre-registration did not enumerate**: `decision =
nothing`. Maez never chose to speak, so it is not the SUPPRESSED case, which
requires a draft that *was* chosen and then failed to survive the audit.

It therefore exercises none of:

- generated → chosen → delivered → remembered chain
- audit transformation (`audit_ran=False`)
- memory-row provenance (`delivered_text_origin`, `audit_transformed`)
- id reconciliation **across both records** — only the transition record exists

**A `decision=speak` event is required.** The watcher is re-armed to wait for
one specifically, rather than firing on the next decline.

## An incidental finding worth keeping

`cycle` is **not** a stable identifier across daemon restarts. A query for
`cycle=50` returned three rows from Aug 30–31, all from earlier daemon runs, none
carrying a `candidate_id`. The repair's `proactive_candidate_id` and
`speech_transition_id` are unique precisely because they do not rely on `cycle`
alone — but any future archaeology keying on `cycle` by itself would silently
mix daemon lifetimes.


---

# Attempt 2 — 2026-09-01 — SUPPRESSED branch PASSES

Thirteen transition records now exist. The last is the first
`decision=speak` event under the repair:

```
transition_id   st_e855e439183d69d0
candidate_id    caf55e9d9ae544bd     cycle 650
decision        speak
audit_ran       True   mode=shortcircuit  rewritten=True  flags=1
draft           199 chars   sha 884bfee0…
post-audit       34 chars   sha 8da541f5…   omitted sentences: 1
delivery        suppressed   reason=shortcircuit   final_text ""
```

This is the **SUPPRESSED** case as pre-registered. Graded without reading the
draft — content is Stage 2, and this witness is provenance only.

| pre-registered condition | verdict |
|---|---|
| generated/chosen intent exists in the research transition record | **PASS** — 199-char draft present, `draft_sha256` verified against the text, `decision=speak` recorded |
| delivery says suppressed | **PASS** — `delivery_state=suppressed`, `reason=shortcircuit`, `final_text` empty |
| **no autobiographical speech row exists** | **PASS** — 0 rows for candidate `caf55e9d9ae544bd`; **0 proactive rows stored at all since the repair landed**; the newest such row in the store is still `2026-09-01T03:24:37`, the pre-repair fried-rice row |

Transformation was additionally recorded although this branch does not require
it: 199 → 34 chars, one derived omitted sentence, `post_audit_sha256` verified,
draft and post-audit hashes distinct.

**The thing that was destroyed on the fried-rice event is now preserved.** Maez
chose to say 199 characters, the audit reduced it to 34, and none of it was
spoken — and all three of those facts survive as separate, hash-verified records
instead of vanishing.

## What this does NOT close

The pre-registered closure sentence names four things: *generated/chosen intent,
substrate transformation, delivered speech, and autobiographical record*. This
witness exercises three. **`delivered speech` is not among them** — nothing was
delivered, so the delivered → remembered arc has still never run live:

- `delivered_text_origin` / `audit_transformed` on a memory row: unexercised
- `speech_transition_id` join from a stored row: **0 rows carry it anywhere**
- `model_rewritten` vs `model_output` on a real delivery: unexercised

So the honest close is narrower than the pre-registered sentence:

> **Proactive speech ancestry, SUPPRESSED branch — LIVE CLOSED.**
> A chosen-but-unspoken draft is preserved with its transformation, and creates
> no autobiographical speech row.

Whether that is sufficient to close the whole ancestry claim, or whether a
delivered event is required first, is the owner's call. The watcher stays armed
for a `decision=speak` that reaches delivery.

## A bare count, interpretation deferred

Of 13 candidates: **12 `decision=nothing`, 1 `decision=speak`**, and that one was
suppressed. Eleven of the twelve declines have an identical 7-char draft hash
(`46ea8ad0…`, the literal `NOTHING`); one declined with a 107-char draft.

Recorded as a fact only. **Stage 2 has not begun**, no draft has been read, and
nothing about salience or recency is claimed.


---

# Delivered witness — PRE-REGISTERED, pending

The full claim stays **OPEN**. The suppressed witness cannot prove the part
repaired after the fried-rice incident: **delivered → remembered with truthful
transformed provenance.** The watcher stays armed until the first natural
`decision=speak` that actually reaches Telegram.

## Branch A — audit leaves the draft untouched

```
generated/chosen draft == delivered artifact == autobiographical document

delivered_text_origin   model_output
audit_transformed       false
speech_transition_id    joins memory <-> transition
proactive_candidate_id  joins memory <-> transition
```

## Branch B — audit transforms it

```
generated/chosen draft != delivered artifact

transition record   preserves the original chosen draft
                    preserves the post-audit / delivered artifact
                    records the transformation

memory              document == actual delivered artifact
                    delivered_text_origin  model_rewritten
                    audit_transformed      true
                    speech_transition_id   joins exactly
                    proactive_candidate_id joins exactly

unsaid material     absent from ordinary autobiographical memory
```

## Required in either branch

> **The stored row alone must establish WHETHER transformation occurred.**
> The research transition log is needed only to recover **how**.

## Closure, if the delivered witness passes

> **Proactive speech ancestry — LIVE CLOSED.**
> Generated/chosen intent, substrate transformation, delivered speech, and
> autobiographical record remain distinguishable and joinable.

Only after that does Stage 2 begin.

## The suppressed event is NOT Stage-2 Event 1

`st_e855e439183d69d0` remains the **suppression witness**. It was generated
before the richer context aperture exists, and it never reached the owner.

The 12/1 counts stay bookkeeping, not interpretation:

- 12 `decision=nothing` does **not** mean Maez has little to say;
- 1 `decision=speak` does **not** establish a speech rate;
- 1-of-1 speak being suppressed says **nothing general** about the auditor;
- the 107-char decline may be interesting later, but reading it now would begin
  Stage 2 before the ancestry is closed.

## The result already hiding in this witness

The fried-rice event left us unable to distinguish

> Maez chose something → substrate removed part → owner saw the remainder.

The suppressed event preserves a harsher case intact:

> Maez chose something → substrate transformed it heavily → **owner saw nothing**

and the organism's autobiography correctly contains **no claim that it spoke**.

> **Unexpressed intention is part of developmental evidence, but not part of
> autobiographical speech.**


---

# Delivered witness — 2026-09-01 16:38 UTC — BRANCH A PASSES

```
transition_id   st_83070fe3e66251d7    candidate 2434556fbf86480f
decision        speak                  delivery  delivered
audit_ran       True   mode=noop  rewritten=False  flags=0
draft 328  ->  post-audit 328  ->  delivered 328
all three hashes identical: 8cf946191969…
```

**Branch A — audit leaves the draft untouched.**

| pre-registered requirement | verdict |
|---|---|
| generated/chosen draft == delivered artifact == autobiographical document | **PASS** — one sha256 across all three |
| `delivered_text_origin = model_output` | **PASS** |
| `audit_transformed = false` | **PASS** (stored in the bool column as `0`) |
| `speech_transition_id` joins memory ↔ transition | **PASS** — `st_83070fe3e66251d7` on both |
| `proactive_candidate_id` joins memory ↔ transition | **PASS** — `2434556fbf86480f` on both |
| **the stored row alone establishes WHETHER transformation occurred** | **PASS** — `delivered_text_origin` + `audit_transformed` answer it without opening the research log |

*(An earlier pass read `audit_transformed` as absent. That was my query omitting
Chroma's `bool_value` column, not a missing field. Corrected before grading.)*

## Closure

> **Proactive speech ancestry — LIVE CLOSED.**
> Generated/chosen intent, substrate transformation, delivered speech, and
> autobiographical record remain distinguishable and joinable.

Two witnesses together carry it:

- **suppressed** (`st_e855e439183d69d0`): a chosen 199-char draft, transformed
  to 34, spoken never — intent and transformation preserved, no speech row
  created;
- **delivered** (`st_83070fe3e66251d7`): an untouched draft delivered whole and
  remembered with a truthful origin and a working join.

## The precise limit of this closure

**Branch B has not been exercised.** `model_rewritten` has never been written to
a memory row, because no delivered utterance has yet been transformed. The
suppressed witness had `rewritten=True` but was never delivered; this witness was
delivered but never transformed.

The *path* is proven — a transformation is recorded (suppressed witness) and a
delivery is joined (this witness) — but the **combination** remains unobserved
live. Worth stating rather than letting the closure imply more than it earned.

## Stage 2 may now begin

The ancestry is closed, so drafts may be read. Of 26 candidates recorded: 24
`decision=nothing`, 2 `decision=speak`, of which 1 was suppressed and 1
delivered. Still bookkeeping — no draft has been read and nothing about salience
or recency is claimed.
