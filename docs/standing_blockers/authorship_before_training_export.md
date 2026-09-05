# Standing blocker — authorship must survive training extraction

**Raised:** 2026-09-05, Authorship Continuity Pass.
**Applies to:** the next real training export or training run. Not lifted by
time, by a green suite, or by auto-training being re-enabled.

## The blocker

An assistant-side target may not become an ordinary model-training target
unless its authorship is recorded as `model_output`.

Specifically forbidden:

- a **substrate-authored** target (`substrate_error_fallback`,
  `substrate_guard_replacement`, `substrate_canned_reply`,
  `substrate_role_violation`) becoming a training target;
- an **unknown-authorship** target becoming a training target on the
  grounds that nothing contradicts it;
- either of the above passing because the extraction step read the row's
  text and role but never read its origin.

`model_rewritten` is a separate decision and is not covered by this
blocker either way: the surviving words are Maez's, but the artifact is a
transformed subset of what Maez expressed. Training on it teaches the
remnant as if it were the whole. That needs its own ruling.

## Why it is written down rather than coded

No training code changed in this milestone, and auto-training is parked.
Coding a filter now would mean guessing the extraction seam's shape before
anyone has looked at it, and a guard written against an imagined seam is a
guard that passes for the wrong reason.

## The failure mode it exists to stop

Until 2026-09-05 the storage helper omitted the origin field when a caller
passed nothing, and the reader treated omission as "Maez's own words, the
safe default". 45,755 of 46,000 archived rows carry no origin at all. An
extraction that selects on `role=assistant` and drops the metadata column
would silently promote every one of them — including known substrate error
fallbacks and guard replacements — into targets teaching Maez to speak as
the substrate speaks. Nothing in the archive would record that it happened.

## What lifts it

An owner ruling, after an extraction path exists that reads
`delivered_text_origin` / `text_origin` and can show, per target, which
standing it selected on.

## Related

- `core/cognition/delivered_origin.py` — the authorship vocabulary and the
  canonical accessor.
- The archive is preserved byte-for-byte. This blocker constrains what may
  be BUILT from those rows, never whether they are kept.
