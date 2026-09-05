# G3/G7 — Candidate Delivery repair: PRE-REGISTRATION v2. NOT IMPLEMENTED.

Supersedes the v1 preregistration of 2026-09-05. Written under the repaired
G4 coverage and G5 wire semantics, which v1 could not assume.

**Candidate Delivery is OFF** (`config/.env`, `MAEZ_CANDIDATE_DELIVERY_ENABLED=0`),
verified through the real loader. Nothing here is implemented, and the flag does
not move until this preregistration is ruled on.

## Standing that does not change

The **17 existing receipts are preserved**, byte-identical at
`sha256 371b8513…`. Their historical claim stands exactly as recorded:

> **envelope transport witnessed; interpretation content absent.**

No row is edited. No receipt is retroactively upgraded by anything below. A
repair that succeeds proves something about FUTURE deliveries; it says nothing
new about these seventeen, whose packets contained the literal string
`content: not recorded in the candidate store`.

## The defect being repaired

The producer stores the nominated span at `candidate.text`
(`self_nomination.py:245`, `formation_runtime.py:248`). Successful nomination
leaves outer `detail` empty. Both consumers read `detail`
(`inbound_core.py:1145`, `delivery_seam.py:189`). The sole successful candidate
has `text` = 93 chars and `detail` = 0, and its digest verifies against its own
canonical digest function — so the store is intact and the readers address the
wrong field.

---

## Requirements

### D1 — canonical content

The bytes consumed by recognition and delivery are the producer's canonical
`candidate.text`, exactly.

- `detail`, or any other field, may **not** silently substitute for it.
- An empty or absent `candidate.text` is a **refusal**, never a fallback to
  another field and never an empty string presented as content.

**Falsified by:** any delivered content whose bytes differ from the stored
`candidate.text`; any read of `detail` on the delivery path; any substitution
that leaves no receipt.

### D2 — source integrity

Candidate id and digest are verified against the canonical stored candidate
**before** delivery.

- Mismatch ⇒ **refuse**. Never reconstruct, repair, re-derive, or approximate
  the content.
- The refusal is recorded with the observed and expected digests.

**Falsified by:** delivery proceeding on a digest mismatch; any code path that
rebuilds content from a hash, a prefix, or a summary.

### D3 — selection invariance

Delivery receives **the exact candidate identity selected by C1 recognition**.

Between nomination and delivery there is **no** second retrieval, no rerank, no
substitution, no regeneration of the interpretation, and no "helpful" fallback
to a different candidate when the selected one cannot be delivered — the correct
outcome there is refusal.

**Falsified by:** any store read, ranking function, scoring call, or similarity
lookup on the path from nomination to delivery; a delivered id differing from
the nominated id; a non-empty delivery when the selected candidate was
unavailable.

**Witness (D9.7):** an AST control over the delivery path asserting no
retrieval/rank/score/select symbol is reachable, plus a runtime control in which
the store is mutated between nomination and delivery and the delivered identity
is unchanged.

### D4 — wire witness

The exact canonical candidate bytes and their hash are shown present in the
**authoritative post-sanitization planner frame**, using the repaired G5
semantics (`declared_coverage`).

- Authoritative frame available ⇒ verify against it; record
  `declared_coverage: wire_frame`.
- Authoritative frame unavailable ⇒ **delivery coverage is `unknown`**, never
  `verified`. Absence of the frame is not evidence that the original equalled
  the wire.

**Token identity is a separate, stronger claim.** Wire-text presence establishes
that the bytes were in the transmitted frame. It does **not** establish what the
tokenizer produced, nor that two frames tokenize alike. That claim requires its
own witness and may not be inferred from this one.

**Falsified by:** a delivery marked verified with no authoritative frame; a
token-level claim resting on wire-text presence alone.

### D5 — coverage propagation

The G4 population standing — `complete` / `incomplete` / `unknown` — survives
into the recognition and delivery receipt wherever a population claim is made.

**Selecting a candidate does not increase knowledge of the population.** An
incomplete or unknown population stays incomplete or unknown after selection.

Operational failure remains the orthogonal dimension (`operation: ok|failed`);
a failed operation carries `coverage: unknown`.

**Falsified by:** any receipt whose coverage is `complete` while the reader's
population knowledge was `incomplete` or `unknown`; coverage being dropped
rather than propagated.

### D6 — revision discovery

The live caller obtains revision standing from the **canonical revision
mechanism**, not from an empty default handed in at the call site.

Three outcomes, all distinguishable, none collapsing into another:

| outcome | meaning |
|---|---|
| `revisions: none` | the canonical mechanism was consulted and reports no revisions |
| `revisions: [...]` | revisions found |
| `revisions: unknown` | the revision store was unavailable or the lookup failed |

**A lookup failure may never present as "no revisions exist."**

**Falsified by:** an empty revised-id set reaching recognition without a lookup;
any path where store unavailability yields `none`.

### D7 — R10 refusal

A **revised** candidate without its applicable revision envelope **refuses**
delivery.

Supplying the canonical revision ancestry permits delivery of the candidate
together with its revision standing — **without modifying historical content**.
The original remains exactly as recorded; the revision travels beside it, never
merged into it, never rewriting it.

**Falsified by:** a revised candidate delivered bare; a delivery in which the
original's bytes were altered to reflect a revision.

### D8 — candidate-ID compatibility

The real existing `ic-…` identifier form is not rejected by an unrelated flat
minimum-length rule. Length was only ever a proxy for "this may be a truncated
display form", which holds for a bare hex string and not for a scheme-qualified
identity minted whole.

Fix the validator contract **prospectively**. **Do not rewrite historical IDs.**

**Falsified by:** `ic-6f026a7b8581` or any well-formed scheme-qualified id being
refused; any historical id being rewritten to satisfy a validator.

---

## D9 — controls, minimum set

Each must be an executed witness, not an assertion about intent.

| # | control | expected |
|---|---|---|
| 1 | **intact candidate, positive** | canonical `candidate.text` bytes delivered and present in the wire frame |
| 2 | **altered candidate text, negative** | digest mismatch ⇒ refusal, both digests recorded |
| 3 | **missing candidate, negative** | refusal; no fallback content, no empty-string delivery |
| 4 | **revised without envelope** | refusal (D7) |
| 5 | **revised with canonical envelope** | delivery of candidate + revision standing; original bytes unchanged |
| 6 | **revision store unavailable** | `revisions: unknown` and the ruled outcome — never `none` |
| 7 | **second-retrieval / rerank absence** | AST: no retrieval/rank/score symbol on the path; runtime: store mutated between nomination and delivery, delivered identity unchanged |
| 8 | **authoritative wire frame unavailable** | delivery coverage `unknown`, not verified |
| 9 | **`ic-` id compatibility** | the live 15-character id is accepted (D8) |
| 10 | **coverage propagation** | an `incomplete` population stays `incomplete` through the delivery receipt (D5) |

---

## D10 — claim boundary

Structural success establishes **exactly this and no more**:

> The exact selected historical interpretation, with its available standing and
> revision metadata, was transported into the authoritative planner wire frame
> without substitution.

It does **not** establish: relevance, belief, learning, behavioural influence,
correctness, subjective remembering, or developmental change. Nor does it
establish that the interpretation was read, weighted, or acted on.

Any of those requires its own pre-registered counterfactual —
delivered-vs-withheld on matched inputs — and a persistent-learning claim would
additionally need to branch before the formative experience, so acquired
descendants are part of the history intervention rather than carried across it.

## Out of scope

Improving which candidate is selected; changing recognition scores (the current
records nominate at score 0, which is a separate question); reactivating the
flag; and any Developmental Transfer work.

**Do not implement until this preregistration is ruled on.**
