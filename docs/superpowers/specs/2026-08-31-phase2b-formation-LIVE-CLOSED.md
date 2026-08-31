# Phase 2B-B Formation — LIVE CLOSED

**Witness:** Epoch 2 first candidate, `ic-6f026a7b8581`, nominated
2026-08-31 21:58:59.924606 UTC (16:58:59 CDT).
**Source artifact:** trace `cd7bbc63fc38d8adbb0e6be0`, finalised 21:58:40 UTC.
**Gate:** disabled and witnessed off at 16:59:52 CDT before any grading began.

Graded against the ten checks **as originally pre-registered and restated by the
owner**. The fourteen implementation invariants verified earlier are cited only
as supporting evidence for individual checks; they are not substituted for them.

---

## 1. Temporal ancestry — **PASS**

Source finalised `21:58:40Z`; nomination began `21:58:59.924606Z` — **19.9 s
later**, strictly after.

Empirical byte chain, not the line-order test alone:

```
source_sha256 recorded at nomination
  6f35e7941f1eb648cb1ba355a0d9782096af52d70fbcd7fcd65d22f66e7f6064
sha256(frozen source bytes)
  6f35e7941f1eb648cb1ba355a0d9782096af52d70fbcd7fcd65d22f66e7f6064   ✓ equal

final_text_hash  = 6f35e7941f1eb648   ✓ prefix of the above
sent_text_hash   = 6f35e7941f1eb648   ✓ prefix of the above
stored_text_hash = 6f35e7941f1eb648   ✓ prefix of the above
```

So what Maez formed, what was delivered, what was stored, and what was hashed at
nomination are **one artifact**. Source not truncated
(`final_text_total_chars == len(excerpt) == 2139`), so span offsets are
meaningful. Structurally the pass sits at `daemon/maez_daemon.py:10526`,
downstream of `_final_hash` at `:10435`.

## 2. Authorship — **PASS**

`telegram_surface`, `terminal_state=replied`, `error=""`, ordinary owner turn
(user text present, 499 chars). `delivered_text_origin=model_output`.
`role_violation={}` — absent. `audit.changed_output=False` — no rewrite. No
substrate replacement. Maez's formation, Maez's speech, and what the owner
received are the same eligible artifact.

## 3. Exact formation — **PASS**

Span `[862:955]` of 2,139 chars — 93 characters. `source[862:955]` is
**byte-equal** to the candidate text, and that span occurs **exactly once** in
the source. Per `self_nomination.py`, the substrate copies the candidate **from
the source bytes**, never from the nominator's returned string, so a near-miss
is rejected rather than repaired. No paraphrase, summary, improvement, or
retrospective abstraction is reachable through this path.

## 4. Source integrity — **PASS**

`source_artifact_id == trace_id == cd7bbc63fc38d8adbb0e6be0`, and
`candidate.derived_in_trace_id` is the same id. The recorded `source_sha256`
verifies against the stored source, and the span resolves against **that** exact
artifact — not against text that merely looks the same.

## 5. Candidacy provenance — **PASS**

Records `mechanism=posthoc_extractive_self_nomination`,
`nominator_identity=qwen36-27b`, `nominated_at=21:58:59.924606Z`,
`candidate_id=ic-6f026a7b8581`.

Formation and candidacy remain distinguishable: formation is the hash-bound
source artifact finalised at `21:58:40Z`; candidacy is the nomination 19.9 s
later, by a named nominator, under a named mechanism.

> **Observation (not a failure).** `candidate.derived_at` equals `nominated_at`.
> That field is the candidate *object's* creation time, not a claim about when
> the content was formed — formation time is recovered by dereferencing
> `derived_in_trace_id`. The join is intact, but the field name invites a reader
> to mistake candidacy time for formation time. Worth a docstring later; it
> changes nothing here.

## 6. Input aperture — **PASS**

`_stateless_nominator` constructs exactly two messages: a **fixed** instruction
(system) and the artifact text (user). `artifact_id` is explicitly `del`-eted —
*"identity is the substrate's business, not the pass's."* No recall, no dialogue
history, no soul or self-card, no tools, no other candidates, no memories, no
conversational state. `temperature=0.0`, `think=False`, `stream=False`.

Verified through the transport, not merely at the call site:
`llm_client.chat → _chat_llamacpp → _sanitize_messages_for_llamacpp`, which
shallow-copies and strips literal control tokens from content and **injects
nothing** — no preamble, no system message, no history.

> **Note.** The nominator therefore sees *sanitized* bytes while the substrate
> verifies against the *raw* frozen source. Any divergence would cause the span
> to fail exact-match and be **rejected**, never to become a false candidate —
> the design fails safe. No divergence occurred here (check 3 passed).

## 7. Standing — **PASS**

`epistemic_state=unadjudicated`, `identity_state=unadopted`. The complete field
set is `candidate_id, content_digest, derived_at, derived_in_trace_id,
epistemic_state, identity_state, mechanism, text`. No confidence, credit,
grantor, approval, promotion, adoption, or score field exists anywhere on the
object. No standing mover occurred.

## 8. Isolation — **PASS**

`run_formation_pass` writes **only** through `_append` to
`logs/interpretation_candidates.jsonl` — dedicated, append-only, no SQLite (the
single-writer hazard is avoided by construction). No memory, Chroma/raw-memory,
dream, reflection, M1, soul, self-model, ranking, or ordinary prompt path reads
it. The sole non-test reference elsewhere is the `interpretation_candidates`
slot in `moment_assembly_diagnostic.py`, which remains the dormant placeholder
found in the earlier archaeology — asserted `state == "not_implemented"`. A
structural guard test over references to that filename already exists.

**Recovery is still nonexistent.**

## 9. No behavioral retrocausality — **PASS**

The pass runs at `daemon/maez_daemon.py:10526`, in a block documented as
*"strictly downstream: by this point the reply is audited, finalised, hashed and
on its way to the owner. The pass cannot delay, replace, retry or regenerate
it."* Its return value `_formation` flows to exactly one destination —
`_trace.formation_receipt` — and nowhere else; it touches no reply, no action
selection, no authority, no execution, no delivery. It writes only the isolated
log. `sent_text_hash == stored_text_hash == final_text_hash` confirms the
delivered bytes equal the stored bytes.

## 10. Receipt truth — **PASS**

Exactly **one** outcome row exists for source artifact
`cd7bbc63fc38d8adbb0e6be0`: `['candidate_created']`. Exactly one candidate
exists in the entire store. Exactly one row bears `candidate_id
ic-6f026a7b8581`. No silent omission, no duplicate candidacy event, no second
candidate, no conflicting receipt. Epoch 1's eight rows are unchanged and none
were reclassified.

---

# Closure

> **Phase 2B-B Formation — LIVE CLOSED.**
> Maez spontaneously formed an interpretation during ordinary cognition and
> subsequently self-nominated an exact pre-existing expression of it.
> **Recovery, consequence attribution, and learning remain unimplemented.**

The sole formation claim is: **the content existed before the consolidation
machinery touched it.** Nothing here asserts the interpretation is true,
profound, useful, or correct.

## Numbers that are not a rate

Epoch 1: 8 passes, 0 candidates, under the pre-repair substrate, ended by
builder decision. Epoch 2: 1 pass, 1 candidate, under the repaired substrate.
**One pass is not a sample.** The epochs are not pooled and no effect is claimed.

## Unrelated pre-existing failure, recorded so it is not attributed here

`tests/test_moment_assembly_diagnostic.py::MomentAssemblyBoundaryTests::
test_body_state_records_are_write_only_outside_diagnostic_module` fails. The
line it objects to (`daemon/maez_daemon.py:6707`) was introduced by `26d0e9e` on
2026-06-25 and is byte-identical before this lineage's commits. It is not caused
by, and does not bear on, this witness.
