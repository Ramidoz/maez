# Proactive speech ancestry — witness PENDING (pre-registered)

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
