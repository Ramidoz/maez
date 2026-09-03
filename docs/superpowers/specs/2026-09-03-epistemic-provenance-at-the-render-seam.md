# Epistemic provenance at the render seam — pre-registration

Authorized 2026-09-03 after the census (`1bc1778`). **Render only. No filtering, no
reranking, no backfill.**

## Claim

> Wherever stored memory becomes model-visible, each record states what kind of record
> it is. Missing provenance renders as `unknown` and is never inferred.

## Checks

- **P1** one canonical renderer in `memory_manager`; consumers call it. This is a
  property of rendering memory, not a patch per consumer.
- **P2** every rendered record carries the STORED `type`, `provenance_source` and
  `trust_tier` — values as stored, no gloss, no interpretation added.
- **P3** absent metadata renders `unknown`, never guessed, never backfilled. 73.5% of
  rows have none, so this is the common case, not the edge.
- **P4** the dream framing no longer calls records "observations you've had about his
  work" — neutral "recent memory records" instead.
- **P5** both content-only seams are converted: `dream_state.py:475` and
  `telegram_public.py:300`.
- **P6** no filtering, no reranking, no exclusion. Record order and membership are
  byte-identical to before; only the rendered line changes.
- **P7** the dream ancestry receipt keeps recording what it recorded; a changed
  `rendered_input_sha256` is expected and is the evidence the seam moved.

## Explicitly not in this change

- No exclusion of `proactive_opinion` from dreams.
- No backfill of the 32,618 untyped rows.
- No EIE / DIR in any ranking.
- Nothing about **correction**: a diagnosed-false utterance will now say
  "I inferred this" and still not say "this was later shown wrong." Queued separately
  below.

## Queued, not started

> **Diagnosed false utterances remain in the archive after the producing defect is
> repaired.** "It's 5:00 AM where you are" and the air-fried-rice-paper repeat are
> still live dream inputs. Provenance labels say who authored a row, not whether it was
> later shown wrong. This needs an append-only correction/supersession mechanism —
> the same shape as `lifecycle_boundary_invalidated` — and it belongs **before C1**.

### Design note, recorded 2026-09-03 — NOT built

Append-only and plural. No deletion, no rewritten row, no canonical `truth=false`, and
**multiple revision events must be allowed to disagree**.

```
epistemic_revision_event
    target_artifact_id
    relation_to_target   contradicts | qualifies | narrows | supersedes | retracted | other
    revision_origin      owner_correction | sensor_evidence |
                         substrate_defect_finding | self_retraction | other
    basis_artifact_ids
    actor
    created_at
```

**Two orthogonal axes, because a single `event_type` conflates two questions:** what
happened epistemically to the old claim, and why it became unreliable.

`"It's 5:00 AM where you are"` is the case that forces the split. The proposition was
false, but the developmental fact is not "Maez believed something wrong" — the body
supplied no clock aperture at all and Maez generated from the evidence it had. The
record must be able to say *later evidence **contradicts** this claim, and the
contradiction traces to a **substrate defect*** without rewriting history into "Maez
lied" or "Maez alone was wrong."

> **Epistemic status and causal responsibility are different coordinates.**

The same shape as everything else this program keeps finding: two things that look like
one field until a real incident separates them.
