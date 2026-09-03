# Active-episode recency weighting weakness — OBSERVED; aperture side GRADED **D**

Frozen 2026-09-02. **Nothing changed. Not interpreted, not repaired.**
Turns `96bea37c0f8f` (21:19:04Z, "What's up?") and `1ca24cc0c2d4` (21:20:11Z,
"What workout?"). Evidence:
`docs/superpowers/witness/evidence/2026-09-02-active-episode-recency/`

## What happened

Asked "What's up?", Maez closed with *"Did you manage to get through that workout, or
is it still on the agenda?"* — reaching into an older thread and presenting it as
currently active. Challenged, it diagnosed itself cleanly:

> "I was reaching back to older context and presenting it as if it were still current."
> "I don't have a record of you mentioning a workout in our recent exchanges. The 'legs'
> and 'gym' references I cited were from earlier interactions."

Then, after the owner re-anchored the topic, a later statement about going to the gym
around 6 pm caused Maez to weave the *just-closed* time/windows topic back into it.

Four temporal statuses are being collapsed:

- current active topic
- recent but **closed** topic
- longer-term routine or standing fact
- old retrieved memory

## What reached cognition

Turn `96bea37c0f8f`, `reply_path=focused`, **19/19 items delivered**: 3
`dialogue_anchor`, 5 `memory_evidence`, 11 `memory_context`.

The live renderer is **v2** (`MAEZ_RECALL_CITATION_RENDER_V2=1`), which emits per item:

```
[E#] · date: <date|(none)> · provenance: <method>/<status> · source: <type> · authority: <label>
```

so a date FIELD was present on every item.

### A near-miss worth recording

My first probe resolved the renderer as **v1** — which carries no date at all — and I
was one step from filing "the aperture omits recency entirely." The flag lives in the
systemd EnvironmentFile: invisible in `config/.env` and absent from my shell, present
in `/proc/<pid>/environ`. Caught by re-evaluating under the daemon's own environment.
The scar already existed; the instrument still had to be pointed at the right process.

## The link, now traced: **D — ABSENT AT SOURCE**

The date field existed and was empty. `temporal_provenance` is populated in exactly one
place:

```python
# core/brain/brain_loop.py:269
method = meta.get("temporal_match_method")
temporal_provenance = None
if method:
    temporal_provenance = {...}
```

and `temporal_match_method` is attached only by `memory_manager._tag_temporal_rows()`,
which runs only on the **temporal-match** path — the one that needs an
`AbsoluteRecallWindow`, i.e. a **date cue in the owner's question**. "What's up?" has no
date cue, so the tag was never applied, so provenance was `None`, so renderer-v2 emitted
`date: (none) · provenance: none` for every memory item.

And the item's text is the bare chunk:

```python
# core/brain/brain_loop.py:287
text = sanitize_prompt_text(str(row.get("content") or ""))
```

no age, no timestamp.

### The protection exists, on the other path

`memory_manager.format_for_prompt_with_receipt` wraps every chunk in a `<RECALLED
tier=… age="2 hours ago" date=… />` envelope, and its docstring says why:

> so the model cannot mistake prior material for present observation

That envelope is built for the legacy megaprompt recall block. **It does not reach the
focused path** — which is the live path on 24 of 24 owner turns. The organism has a
defence against exactly this failure, wired to a route that no longer runs.

### So: did Maez see "this gym memory is old"?

**No.** On an ordinary question with no date cue, the focused working set carries
memory content with no age, no timestamp, and an explicitly empty date field. The next
repair belongs in **memory anatomy**, not cognition.

Cognition's contribution is not therefore zero — nothing forced it to assert currency
about undated material — but the aperture gave it nothing to weigh.

### Witnessed vs reconstructed

**Witnessed:** the 16 item identities and source types (frozen receipt); renderer v2
live in the daemon's environ; the code of all four links.
**Reconstructed:** that `temporal_provenance` was `None` on this specific turn. The
receipt preserves item identity but not the provenance field, so the runtime value is
gone. The inference rests on the absence of a date cue in "What's up?"; it is not a
preserved runtime artifact and is marked as such.

## Also observed, and not a defect

**Correction integration worked.** Every correction was absorbed and acted on rather
than defended. The weakness is in initial temporal weighting, not in the ability to
revise.

## Held

No repair. In particular, **no "prefer recent messages" rule** — human continuity is not
pure recency either, and the distinction Maez needs is between *old but relevant* and
*old and currently inactive*. A recency preference would flatten exactly the four
statuses that need separating.

Next step, when authorized: determine whether recall populates `temporal_provenance`
for `memory_context` / `memory_evidence` items, which resolves aperture-vs-cognition.
