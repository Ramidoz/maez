# Producer attribution — measurement note and forward pre-registration

## The measurement note

Of **1,092 recorded inference passes, 254 carry an empty `producer_id`**:

| purpose | passes with no producer |
|---|---:|
| `daemon_cycle_generation` | 116 |
| `owner_reply` | 80 |
| `daemon_cycle_rewrite` | 30 |
| `owner_recall` | 28 |

**Surface coverage is therefore INCOMPLETE, and every claim resting on it
inherits that limit.** The G1 census surface map is a statement about the
surfaces that DID attribute themselves; it is not an inventory of all surfaces.

This is the same defect class as G4: a population that is partly unknown must
not be reported as complete. It is recorded here so the census cannot later be
read as exhaustive.

## Forward pre-registration — attribution, not reconstruction

| # | requirement | falsified by |
|---|---|---|
| **P1** | every new inference pass carries a **non-empty `producer_id`** naming the call site that produced it | any new pass recorded with an empty producer |
| **P2** | a call site that cannot name itself **fails closed** — the pass records `producer_id: unattributed` explicitly, never an empty string that reads as absence-of-problem | a silent empty producer |
| **P3** | the 254 historical rows are **left exactly as they are** | any edit, backfill, or inferred producer written to a historical row |
| **P4** | coverage claims state the attributed fraction, e.g. "N of M passes attributed", rather than asserting a complete surface map | any claim of complete coverage while unattributed passes exist |
| **P5** | a **known-producer census** is only valid over the attributed subset, and says so | a census presented over all passes |

**No guessed historical backfill.** The 254 rows' producers are UNKNOWN and
must remain unknown: `purpose` narrows the candidates but does not determine the
call site, and writing a plausible producer would manufacture exactly the kind
of evidence this program exists to prevent.

    Unknown stays unknown. Never infer a field to fill it.

## Scope clarification — `tests/test_memory_index_size.py`

Raised by the external audit's falsification table, and correct.

That test proves **development-assistant memory-index hygiene only**: the size
of `MEMORY.md` in the Claude assistant's own memory directory, and that its
`[[pointers]]` resolve. Its default store is the assistant's memory directory,
not Maez's.

It establishes **nothing** about Maez's runtime memory, autobiographical
continuity, retrieval quality, or developmental transfer. The commit that added
it was titled "verify memory graph", which reads more broadly than what it
tests. The test's own docstring now says so.
