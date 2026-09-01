# The stored proactive remnant — provenance classification

**Read-only. Nothing changed.** Row `5d04fa6b-516a-4240-8423-167e3d9f803b`,
the stored artifact for proactive opinion `4f467d243f844bbe` (cycle 550).

## Classification

> **B. PROVENANCE LAUNDERING** — the remnant is stored as pure Maez output.
>
> The **C** property additionally holds: even had an origin been present, the
> organism could not recover that the delivered utterance is a partial remnant
> of a larger chosen draft.

## The stored row, in full

```
document (50 chars)  "Thai basil fried rice is the perfect comfort fuel."
provenance_source    introspection
trust_tier           lived
type                 proactive_opinion
surface              daemon_proactive
sent_to_owner        1
cycle                550
source_window_count  20
timestamp            2026-09-01T03:24:37.696835+00:00
concept_tags         thai,basil,fried,rice,perfect,comfort,fuel
```

**There is no origin field of any kind** — no `delivered_text_origin`, no
`egress_origin_class`, no audit reference, no `model_rewritten`.

This is not because the store lacks the concept. The same store carries
`delivered_text_origin` on **64** rows and `egress_origin_class` on **43**. The
fields exist and are populated elsewhere; they were simply absent here.

So the remnant sits in memory as a `lived` `introspection` utterance —
indistinguishable, to any later reader, from something Maez said whole.

## The draft is gone

`draft_chars=188` is the only surviving record of what Maez chose to say. A
query for a 188-character `proactive_opinion` document returns **0 rows**. The
text exists nowhere: not in the raw store, not in the trace, not in the logs.

For contrast, the four preceding proactive opinions are 231, 242, 240 and 295
characters. The 50-character row is conspicuously short — consistent with being
half a thought, not a short one.

## Joinability

The stored row carries `cycle=550` but **not** the proactive candidate id
`4f467d243f844bbe`. Recovering the omission event therefore requires going
through `maez.log` by cycle number — and those logs rotate. The join to the audit
event is weak and time-limited; it has already partially expired for this witness
(the 22:24 lines now live in `maez.log.1`).

## What this makes true

Three authorship states exist, and the record collapses them:

```
generated:  188 chars
chosen:     188 chars   <- Maez decided this was worth saying unsolicited
delivered:   50 chars   <- what the substrate allowed through
stored:      50 chars, as lived introspection, unmarked
```

> **The mouth is allowed to constrain expression. It must not erase the
> difference between what the organism chose to express and what the substrate
> allowed through.**

## Frozen status of the fried-rice event

> **PROACTIVE MOUTH confirmed; delivered artifact is a partial audit remnant;
> original speech intent unrecoverable. Therefore salience quality is
> UNDETERMINED.**

No change to salience, recency weighting, speaking threshold, audit policy or
proactive cadence. The evidence needed to judge any of them does not exist for
this witness.
