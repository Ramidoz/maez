# Candidate Delivery — LIVE CLOSED

Natural witness, unprompted, on an ordinary owner turn. **No behaviour was changed to obtain
it and none has been changed since.** Evidence frozen at
`docs/superpowers/witness/evidence/2026-09-04-candidate-delivery-live-closed/`.

## The turn

Recorded 2026-09-04T22:35:59Z, turn `a65b59ec22054d69…`, container
`19de6dd9-efbf-46c8-ab7f-741457398d79` — the owner's message about leaving the snapshots
alone. Owner segment 356 chars `owner/user_utterance`; reply 177 chars `maez/model_output`.

## Sequence, by timestamp

```
22:35:47   C1 nomination      R-lex · coverage complete · 1 candidate
                              ic-6f026a7b8581 · rank 1 · score 0.0
22:35:48   planner frame      pass ip_26ea8091420948d1 · brain_loop.tool_planner · qwen38-27b
22:35:59   turn recorded      speaker-atomic, both voices
```

**Nomination strictly precedes the frame.**

## Join 1 — the bytes crossed the model boundary

```
receipt   packet_sha256  7f6e3d4346c54593b381098d8a83cc2bbfcbbac0001c92e3d9c5c49192c9c3b4
frame     component sha  7f6e3d4346c54593b381098d8a83cc2bbfcbbac0001c92e3d9c5c49192c9c3b4
                         IDENTICAL

pass_id         ip_26ea8091420948d1     producer  brain_loop.tool_planner
model_served    qwen38-27b              role      system   message_index 0
occurrences     1                       chars     559      span 813–1372
message_sha256  20b9b2a7d37dcf61…       (the real frame the bytes sit inside)
declared        ['temporal_proprioception', 'candidate_delivery']
```

Exactly **one** pass in the whole log declares a `candidate_delivery` component, and its
frame-addressed sha256 equals the receipt's. `occurrences: 1` is the declared-then-proven
mechanism confirming a unique exact match rather than a claim. Temporal proprioception is
declared **separately**, so the two are distinct components, not merged.

**A constructed packet is not a delivered packet. These bytes were in the frame.**

## Join 2 — selection was not altered

```
matching C1 receipts for this percept   1
C1 nomination      ic-6f026a7b8581 · rank 1 · score 0.0
delivery nomination ic-6f026a7b8581 · rank 1 · score 0.0     IDENTICAL
delivery.recognizer R-lex                                     copied from C1, not recomputed
seam functions      _render _row_for _sha _write deliver_nominated enabled_by_env
                    live_sink set_live_sink
                    ranking/selection-shaped: NONE
```

No second retrieval, no rerank, no threshold, no candidate substitution. The seam resolves
the identity out of the rows C1 was already given.

**Stated limit:** the pool held **one** candidate, so rank 1 is rank 1 of 1. Nothing was
reordered because there was nothing to reorder. Selection invariance is **satisfied but not
stressed** by this witness; a multi-candidate pool would test it harder.

## What the envelope carried

```
provenance_source   unknown      absent stayed absent
trust_tier          unknown      absent stayed absent
still_current       unknown      literal, never computed
authorship          single_author
segment_coverage    structural   resolved, not defaulted
may_be_causal_root                  false
is_independently_grounded_evidence  false
revision_count      0            no R10 refusal, correctly
outcome             delivered
```

A self-nominated interpretation candidate grounded nothing and rooted nothing — on real
data, unprompted.

## The claim

> **A naturally nominated historical artifact crossed into present cognition with its
> available provenance, authorship, standing, revision state, and current-applicability
> uncertainty intact, without changing selection.**

## Explicitly NOT claimed

Not that the memory was **relevant**, **useful**, **believed**, **learned from**, or
**behaviour-changing**. Nothing here measures whether the delivery affected what Maez did.
Those are later milestones and this witness says nothing about them.
