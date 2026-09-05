# Authorship provenance — era boundary

Non-cognitive record. Two dates, deliberately kept apart, because
conflating them would let the archive appear better-attributed than it is.

## The instrument

**`delivered_text_origin` instrument introduced 2026-08-30.**

From that date some producing paths recorded who authored the text they
had just produced. That is all the date establishes.

## The enforcement

**Authorship-continuity reader enforcement live from the daemon instance
started 2026-09-05 16:23:07.**

From that instance onward, the readers that thread stored replies back
into cognition consult recorded authorship, and absence resolves to
UNKNOWN rather than to model authorship.

## What must not be inferred

**The earlier instrument was not correctly propagated by readers before
this repair.** Between 2026-08-30 and 2026-09-05 a row could carry a
correct typed origin and still be threaded back as Maez's own speech,
because:

- the canonical accessor returned `model_output` when the field was
  missing;
- the shared storage helper omitted the field entirely when a caller
  passed nothing;
- the focused historical-evidence renderer had the row's metadata in hand
  and did not pass it;
- the private web-history reader had no metadata channel at all.

So a row written in that window carries evidence about what its producer
recorded, and no evidence at all about how it was subsequently read. The
presence of the instrument is not the presence of enforcement.

## Historical cycle population — a population-level limit

**741 `daemon_cycle` audit rewrite events, plus 38 `daemon_cycle_retry`,
between 2026-05-30 and 2026-09-04, occurred while row-level origin
linkage was unavailable.**

`fabrication_events` records surface, timestamp and text; it carries no
artifact id and no cycle number, and storage happened after the audit.
The count is therefore a population fact and nothing more.

**No individual stored thought may be classified as rewritten on the
strength of that census.** Matching a stored row to one of those events by
content would be a resemblance between strings dressed as ancestry, which
is the substitution this repository already refuses elsewhere.

## Scope

- Historical rows are untouched: 44,452 raw artifacts, corpus hash
  unchanged, no backfill.
- Text-identification heuristics are audit and cockpit diagnostics only.
  They may not influence authorship and may not appear in any
  model-visible frame.
- Formation, Recognition, Candidate Delivery and their epochs are
  unaffected by this record.
