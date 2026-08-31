# TEST ISOLATION DEFECT — synthetic action outcomes in live derived state

Status: **CHARACTERIZED, NOT CLEANED** (owner instruction 2026-08-30).
Nothing has been deleted or compensated. Read-only analysis against a
byte-copy at `/var/tmp/t_qc.db`.

Not a birth-history issue — `memory/ledger.db` remains 0 bytes and
dormant. Still important, because `quality.db` sits inside Maez's
learning machinery by design.

## The defect

`core/actions/action_engine.py:52` binds a module global at import:

    _quality_tracker = QualityTracker()      # -> memory/quality.db

Any test process that imports production code and drives
`_execute_action` therefore writes synthetic action rows into the live
store. Redirecting an env var cannot help: the path resolves at import,
before any test body runs. This is the same class as the other
instrument failures in this project — **the test believes it is
exercising a replica while one hidden process-global nerve still points
into the organism.**

Proposed architectural rule (owner, 2026-08-30):

> Tests must never bind module-global organs to live Maez stores merely
> because the test process imported production code.

## Scale — far larger than the session that found it

`action_outcomes`, 69,687 rows, 2026-04-07 → 2026-08-31:

| class | rows |
|---|---|
| production-shaped reasoning (`chat:` / `pipeline:` / `recovery:`) | **552** |
| reasoning is a verbatim string literal in `tests/` | **15,373** |
| neither — dominated by dynamically-built test fixtures | 53,762 |

The "neither" bucket is overwhelmingly synthetic too: its largest groups
are `card:card-test-req-id` (`tests/test_capability_acquisition_queue.py`)
and `r10`…`r16` (`tests/test_tier2_decision_action_2026_05_04.py`, which
passes `reasoning=f"r{i}"`). Last 24 hours: **1,479 test rows to 36
production rows**, a 41:1 ratio.

The 232 rows written by this session's suites are a rounding error. The
store is approximately **99% test artifact and has been for months**.

Stable identifying predicates for any future repair: reasoning is a
literal or f-string template present in `tests/`; production rows are
recognisable by the `chat:` / `pipeline:` / `recovery:` prefixes the
brain loop and decision pipeline actually emit.

## Consumer census — can these rows influence anything Maez sees?

Every production reference to the store, and what it does:

| site | reads `action_outcomes`? |
|---|---|
| `QualityTracker.get_stats` / `format_for_context` / `format_insight_for_soul` | **no production caller** — invoked only from `memory/quality_tracker.py`'s own `__main__` demo block |
| `core/evolution/dream_state.py:653` (training eval) | queries table `cycle_scores`, **which does not exist** in this DB; the read raises every time and is swallowed by the surrounding `except` |
| `daemon/maez_daemon.py:12435` (followup loop) | `qt.get_outcome(action_id)` — exact-key lookup only |
| `core/actions/action_classifier.py:229`, `core/memory/source_awareness.py` | path metadata / protection regex, not readers |

The one live read path draws its keys from `memory/followup.db`, which
currently holds **zero** rows carrying an `action_id`. Intersection with
test-authored rows: **0**.

## Classification

**Outcome 1 — the store is effectively write-only for these rows.**

No production consumer aggregates `action_outcomes`; the soul-insight
helper has no caller; the dream-state path reads a table that does not
exist; and the single keyed read has an empty key set. No derived state
has been produced from the synthetic rows, and none can currently reach
action ranking, competence/trust, proposal generation, or memory
admission.

**Honest limit of this claim:** this is evidence about the code as it
stands today. It is not proof that no consumer ever existed historically.
A stronger claim would need the git history of the consumer sites.

## The larger finding

The contamination is the smaller problem. `quality_tracker.py` describes
itself as "an action outcome ledger for Maez… the live loop uses this as
a consent/outcome ledger" — but **nothing reads it in aggregate.** The
organ is inert: Maez has no functioning memory of which of its actions
succeeded. 552 real rows in five months, unread.

That is a body-truth gap of the same family as the ones this episode has
been closing, and it should be triaged on its own merits rather than as a
footnote to a cleanup.

## Not done, deliberately

No deletion, no compensation, no consumer changes. This session's own
suites were isolated at the seam (`tests/test_read_file_aperture.py`
stubs `_quality_tracker`, verified to write zero rows); every other
suite in the repo still writes to the live store.

---

# Terminology debt — `truncated` means two things

Recorded 2026-08-30, **not to be acted on before the content-aperture
witness lands** (changing `search_files` now would contaminate a clean
falsifier for no immediate benefit).

- `search_files.truncated` — true whenever the view is a proper subset,
  including any `offset > 0`.
- `read_file.truncated` — forward-looking: true when more of the file
  follows this window. What precedes the window is carried separately by
  `preceding_unseen`, so a tail-only view still cannot be misread as a
  whole-file view.

Both are internally honest; the field name is overloaded across the two
senses. The eventual convergence should replace the one boolean with
explicit fields — `has_more_after`, `chars_before_offset`, and possibly
`coverage_complete` — rather than asking a single flag to carry
direction, subset-ness and completeness at once.

AMENDED 2026-08-31: `read_file.preceding_unseen` was renamed to
`chars_before_offset` after it caused a live false self-report. Any
converged vocabulary must keep position fields strictly positional — a
sensor may describe the view, but only the reader knows the reading, and
a field name that asserts otherwise will be believed.

---

# Research note — pagination can manufacture continuity

From the negative control in `a908b93`: the previous sensor could page
all the way to EOF, reporting contiguous progress at every step, while
exposing only **9,384 of 32,076 source characters** to the reader that
was acting on it. Every individual page was internally consistent; the
sequence as a whole was a fiction.

**Pagination without observer-relative coverage can manufacture
continuity where none exists.** The cursor must be defined in terms of
what the consumer actually received, not what the producer internally
touched. This generalises well beyond file reading — any paged evidence
source handed to a reasoner is exposed to the same failure, and it is
invisible precisely because the page-to-page arithmetic always checks out.
