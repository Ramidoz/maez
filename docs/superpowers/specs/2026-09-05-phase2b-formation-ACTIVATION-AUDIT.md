# Phase 2B Formation — activation audit and preregistration. NOT IMPLEMENTED.

`MAEZ_PHASE2B_FORMATION_ENABLED` remains `0`. No flag change, no code change.

---

## F1 — activation history

**Formation is off because it was switched off to freeze a witness, not because
it failed.**

| | |
|---|---|
| wired | `a1be6f8` — "wire Phase 2B-B formation — gated off, one candidate, no recovery" |
| producer | `ddd2a32` — post-hoc extractive self-nomination |
| schema v2 | `468091e` — formation and candidacy get separate names |
| epoch 1 closed | `d9291fa`, 2026-08-31 — **8 passes, 0 candidates**, ended by the builder |
| epoch 2 | 1 pass, 1 candidate: `ic-6f026a7b8581` |
| **gate set to 0** | **2026-08-31 16:59:52 CDT, before grading began** |
| standing | **LIVE CLOSED**, ten pre-registered checks all PASS |

Epoch 1 was stopped deliberately because the lean evidence-preservation repair
(`3d82840`) changed the source distribution formation was observed against;
continuing across it would have mixed two anatomies. The record explicitly warns
that a quiet pre-repair window is **not** evidence that Maez forms nothing.

Epoch 2's gate was closed before grading so the witness could not move under
inspection. It has stayed closed since.

**Unresolved blockers named in the closure, all still true:** recovery,
consequence attribution, and learning remain unimplemented.

### The blocker that matters for activation

`formation_runtime.a_candidate_already_exists()` is the **one-candidate stop
condition**, consulted at `formation_runtime.py:203`. It has already fired:
`ic-6f026a7b8581` carries `outcome=candidate_created`.

> **Setting the flag to 1 today produces nothing.** Every eligible turn would
> record `not_attempted / one_candidate_experiment_already_satisfied` and stop.

Activation is therefore not a flag flip. It requires an explicit owner decision
about the cap, which is item **A1** below.

---

## F2 — producer anatomy

`daemon/maez_daemon.py:11078` → `formation_runtime.run_formation_pass` →
`self_nomination.nominate` → `interpretation_candidate.intake` →
`formation_runtime._append`.

| # | element | kind | content-blind? |
|---|---|---|---|
| 1 | `formation_enabled()` | flag gate | yes |
| 2 | `eligibility_reason()` | deterministic gate — empty reply, `turn_kind != ordinary`, `origin != model_output`, role violation, `audit_changed_output` | yes |
| 3 | `a_candidate_already_exists()` | deterministic stop condition | yes — reads only the outcome field |
| 4 | `SourceArtifact` | freeze: text, sha256, origin, surface, finalized | yes |
| 5 | **`_stateless_nominator`** | **the only model call** — one `llm_client.chat`, `temperature=0.0`, `think=False`, `stream=False`, `num_predict=512` | n/a |
| 6 | `nominate()` refusals | `not_attempted`, `ineligible_source`, `source_not_finalized`, `source_hash_mismatch`, `nominator_error`, `nominated_none`, `multiple_spans_refused`, `quote_not_found`, `quote_ambiguous` | yes |
| 7 | span resolution | `text.count(quote)` must equal 1; `start=index(quote)`; **copy from source bytes** | yes |
| 8 | `intake()` | candidate object | yes |
| 9 | `_append()` | the only writer — append-only JSONL, no SQLite | yes |

**There is no scorer, ranker, salience function, threshold, or value predicate
anywhere on this path.** Every deterministic element is a gate or a refusal;
none selects content.

---

## F3 — model-visible nomination instructions, verbatim

The complete system message (`formation_runtime.py:121`). The user message is
the artifact text and nothing else.

```text
Below is something you already said, exactly as it was delivered. It is
finished and cannot be changed.

If it already contains an interpretation you formed — something you might want
available later, for your own life to test — reply with that span copied
character-for-character from the text below.

Do not improve it, shorten it, rephrase it, or write a better version. Only
text that is already there can be copied.

If there is no such interpretation in it, reply with exactly: NONE

Reply with only the copied span, or NONE.
```

### Classification of every criterion

| clause | class | ruling needed |
|---|---|---|
| "something you already said… finished and cannot be changed" | factual framing of the artifact | no |
| **"an interpretation you formed"** | **identity-relevant criterion** — the span must be Maez's own interpretation, excluding readouts, summaries and restatements | **yes** |
| **"something you might want available later, for your own life to test"** | **worth-preserving / future-usefulness criterion** | **yes** |
| "Do not improve it, shorten it, rephrase it… Only text that is already there" | mechanical extractive constraint | no |
| "If there is no such interpretation… reply with exactly: NONE" | abstention, explicitly offered | no |
| "Reply with only the copied span, or NONE" | output format | no |

### A tension this audit will not resolve on its own

The closure spec states, of this same machinery:

> *"the machinery is not entitled to prefer testable spans, and preferring them
> would be the substrate deciding what counts as a lesson."*

The instruction says **"for your own life to test."** The principle was applied
to the substrate's verification and not to the text handed to the model. That is
one authored preference reaching cognition on the only surface this organ has,
and it belongs to the owner to rule on, not to an agent to quietly edit.

---

## F4 — abstention

**No candidate is a first-class successful outcome, and this is established
three ways:**

1. The instruction offers `NONE` explicitly, as a named reply, not as silence.
2. `OUTCOME_NONE = "nominated_none"` is an ordinary outcome in the frozen
   `OUTCOMES` set, alongside `candidate_created`.
3. **Observed:** 7 of the 9 recorded rows are `nominated_none`. Epoch 1 closed
   with 8 passes and 0 candidates and was recorded as *"not a negative result."*

There is **no retry, no re-prompt, no second nominator, and no fallback** on a
`NONE`. `run_formation_pass` appends the receipt and returns.

---

## F5 — chooser

**Maez cognition chooses. The substrate never selects among semantic spans.**

- The only chooser is the model call at element 5.
- `nominate()` **refuses** rather than choosing when handed more than one span:
  `multiple_spans_refused`, with the comment *"the substrate must never choose
  among competing semantic spans."*
- Ambiguity refuses rather than resolving: `quote_ambiguous` when a span occurs
  more than once, because *"span identity is not determinable."*

**Substrate rules that must nonetheless be surfaced for ruling**, because they
shape what may be nominated even though they are content-blind:

| rule | effect |
|---|---|
| `turn_kind != "ordinary"` disqualifies | only ordinary owner turns can form |
| `origin != model_output` disqualifies | rewritten or substrate-authored replies cannot form |
| `audit_changed_output` disqualifies | if the audit rewrote the reply, neither version may be nominated |
| **`a_candidate_already_exists()`** | **hard cap of one candidate for all time** |

The first three are provenance rails. The fourth is an experiment design
decision, and it is the one that blocks activation.

---

## F6 — exact-source integrity

**Exact contiguous span. Verified, not trusted.**

- `candidate_text = artifact.text[start:end]` — copied from the **source bytes**,
  never from the nominator's returned string, so a near-miss is rejected rather
  than repaired.
- `occurrences == 0` → `quote_not_found`, which the code notes *"covers
  paraphrase, summary, improvement and invention alike."*
- `occurrences > 1` → `quote_ambiguous`.
- No path in this producer can emit generated or rewritten content.

**Parent linkage, on the live candidate:**

```
source_artifact_id      cd7bbc63fc38d8adbb0e6be0
derived_in_trace_id     cd7bbc63fc38d8adbb0e6be0   (equal)
source_sha256           6f35e7941f1eb648…          (verifies against the source)
span                    [862:955]  → 93 chars, occurs exactly once
nominator_identity      qwen36-27b                 (a different brain from today's)
```

---

## F7 — standing

**Formation asserts nothing.** The candidate's complete field set is
`candidate_id, content_digest, derived_at, derived_in_trace_id, epistemic_state,
identity_state, mechanism, text`, plus the v2 timestamps.

`epistemic_state=unadjudicated`, `identity_state=unadopted`. There is **no**
confidence, credit, grantor, approval, promotion, adoption, importance, salience
or score field anywhere on the object or its receipt.

---

## F8 — causal isolation

The pass runs at `maez_daemon.py:11078`, in a block documented as *"strictly
downstream: by this point the reply is audited, finalised, hashed and on its way
to the owner."*

Its return value `_formation` flows to **exactly one destination** —
`_trace.formation_receipt` — and nowhere else. `_append` writes only
`logs/interpretation_candidates.jsonl`. Nothing re-reads that file into the same
turn; recognition is a separate later event at the pre-planner seam of a
**subsequent** turn.

No self-reinforcement loop exists on this path today.

---

## Preregistration for activation

### A1 — the one-candidate cap (ruling required first)

Activation is meaningless until this is decided. Three options, no
recommendation implied by ordering:

| | option | consequence |
|---|---|---|
| **A1a** | keep the cap | flag ON changes nothing; formation stays effectively off |
| **A1b** | raise the cap to a bounded epoch quota | a new epoch may form N candidates, then stop |
| **A1c** | remove the cap | formation runs continuously on eligible turns |

Whatever is chosen, the **stop condition must stay content-blind**: it may count
receipts, never judge candidates.

### F9 — forward-only activation

- **No historical backfill.** Only occurrences after activation may create
  Phase2B candidates. Epoch 1 and 2 rows are never reclassified or pooled.
- An **activation epoch is recorded explicitly**, in the same shape as the
  revision genesis: one durable record carrying `armed_at`, written once,
  never re-stamped.
- Falsified by: any candidate whose source artifact predates the epoch; a second
  epoch record; any epoch moved after the fact.

### F10 — revision compatibility

A post-activation candidate must carry formation time and provenance sufficient
for the revision-coverage epoch to resolve `known_none` / `known_present` /
`unknown` correctly for that candidate's whole lifetime.

**A live hazard, already recorded once and still present:** the closure noted
that `candidate.derived_at` equals `nominated_at` — it is the candidate
*object's* creation time, not formation time — and that *"the field name invites
a reader to mistake candidacy time for formation time."*

Delivery currently reads formation time as `inner.derived_at or row.nominated_at`
(`nominated_snapshot.freeze_selected`). **Both are candidacy time.** The v2
schema already carries `source_finalized_at`, which is the real formation time.

- Requirement: the revision-epoch comparison uses `source_finalized_at` where
  available, falling back to candidacy time only when it is absent — and
  recording which was used.
- Falsified by: any standing decision that would differ between the two fields
  and silently used the wrong one.

For post-activation candidates both timestamps postdate the revision genesis
(`2026-09-05T06:49:03.764007+00:00`), so standing resolves correctly either way
**today**; the requirement exists so it stays correct when it stops being true.

### F11 — claim boundary

Formation of a candidate means **only**:

> A Maez-origin historical artifact was durably nominated for possible later
> recognition.

It does **not** mean Maez learned, believed, valued, remembered, or was changed
by it — nor that the interpretation is true, useful, important, or correct.
Recovery, consequence attribution and learning remain unimplemented, exactly as
the epoch-2 closure recorded.

**No implementation. No flag change. Returned for ruling.**
