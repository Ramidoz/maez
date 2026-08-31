# Phase 2B-C — Recovery ancestry (DESIGN ONLY)

**Not implemented. Not activated. No live cue experiment.**
Formation is LIVE CLOSED. Candidate `ic-6f026a7b8581` stays immutable,
`unadjudicated` / `unadopted`. Formation is not reopened.

The question: *can an ordinary later turn cause a stored interpretation
candidate to become available to cognition, with complete causal ancestry?*

---

## 0. The design question first, because it decides the shape

> **What is the recoverable unit: an interpretation, or an interpretation
> situated in the episode in which it was formed?**

The first natural witness answers this empirically rather than by preference.
Maez formed:

> *"I don't have a subjective sense of \*having been\* at the point where I
> didn't know that thing."*

`that thing` is unbound. The expression is **semantically dependent on its
formation episode**. Not decoratively — the proposition is incomplete without it.

So the recoverable unit is **an interpretation plus a provenance link to the
episode in which it was formed**, and those two must never merge:

```text
RECOVERED INTERPRETATION
  candidate_id          ic-...
  candidate_expression  <exact original span, immutable>
  content_digest        <immutability witness>

FORMATION CONTEXT
  source_artifact_id    <formation trace>
  source_sha256         <formation bytes>
  span                  [start:end]
  source_excerpt        <verbatim original source material>
```

The second block is **evidence for interpreting the expression, not the
expression**. It cannot alter candidate content, cannot be edited into it, and
must be visually and structurally distinct wherever it is rendered.

This generalises to a rule worth keeping:

> **Exactness protects authorship; context preserves meaning. Neither permits
> the substrate to rewrite the thought.**

## 1. What the substrate must NOT do: resolve `that thing`

**Prohibited.** No `referent = X` field, from an LLM, a heuristic, a coreference
model, or a human annotation pass folded into the candidate record.

Resolving the anaphor would be *a new interpretation of Maez's interpretation*,
authored by the substrate, wearing Maez's provenance. It is the same failure as
letting the nominator write a cleaner abstraction — moved downstream, where it is
harder to see.

If later cognition needs to know what `that thing` meant, it receives the
formation context and resolves it **then**, as cognition, in the open. The
substrate preserves what surrounded the thought; it does not decide what it
meant.

## 2. How much context — the decision with real consequences

| option | what it decides | consequence |
|---|---|---|
| fixed character window (±N) | N is a hidden semantic parameter | arbitrary; may cut mid-clause; whether the antecedent is included becomes luck |
| paragraph / block boundary | that markdown structure tracks meaning | a rendering artifact standing in for an authorial unit; antecedents routinely sit in a prior block |
| **full source artifact** | **nothing** | no semantic choice by the substrate; cost is purely budgetary |
| source artifact + the cue turn that provoked it | the episode includes the owner's prompt | fullest; drags owner content into the candidate record; larger consent surface |

**Recommendation: the full source artifact, and when it cannot be delivered
whole, an explicit aperture receipt — never a silent window.**

Every windowing option is the substrate deciding how much meaning is needed.
Only the full artifact makes no such decision. Its cost is size (2,139 chars for
this witness), and size is precisely the problem this lineage has already learned
to handle honestly: **decline or receipt, never silently truncate.** If a window
is ever unavoidable, it must state its bounds in-band and record them as a
coverage fact in the recovery receipt.

Whether to include the owner's cue turn is **deferred**, not decided. It widens
what a candidate record carries about a person, and that is a consent question,
not a retrieval question.

## 3. Retrieval mechanism — compared, not assumed

Requirement: do not quietly inherit a mechanism. Causal consequences:

| mechanism | what causes the recovery | consequence for the eventual claim |
|---|---|---|
| **vector similarity** | embedding geometry | cheap and auditable, but systematically biased toward *topical recurrence* and against *analogical transfer*. An interpretation whose relevance is structural would never fire for a topically distant analogue — which is exactly the case a consequence experiment cares about. Confounds the result it is meant to measure. |
| **lexical matching** | surface tokens | the same bias, more brittle. For this candidate — whose key phrase is `that thing` — it would essentially never fire. |
| **LLM judge** | a second model's opinion about relevance | can catch analogy, but inserts a model deciding what Maez should remember, post-hoc and non-deterministically. Reintroduces "the substrate decides what counts" one phase after formation spent its whole design avoiding it. |
| **ordinary memory retriever** | the existing Chroma path | requires inserting candidates into ordinary memory — violates isolation — and makes recovery indistinguishable from ordinary recall in the trace, destroying attribution. |

**Recommendation: do not choose a semantic retriever first. Fix the aperture
first, and make selection the swappable part.**

While the candidate population is in the single digits, *every candidate can be
considered on every eligible turn*. Then:

- `outside_search_aperture` and `coverage_unknown` are **structurally
  unreachable**, so a negative recovery is valid by construction rather than by
  assumption — which is what requirement 4 is really asking for;
- "selection" becomes a **recorded decision over a known population**, not the
  residue of a search;
- competing selection functions can later be auditioned behind a stable, fully
  covered aperture, with the receipt shape invariant across them.

When N outgrows exhaustive consideration, the aperture stops being total — and
that is exactly when those two states become real and must be receipted rather
than assumed away.

## 4. Receipts (requirement 4) — the anatomy already exists

Phase 2B-A shipped the six states and the coverage fields:

| required | in `interpretation_candidate.py` |
|---|---|
| `not_attempted` | `RECOVERY_NOT_ATTEMPTED` |
| `outside_search_aperture` | `RECOVERY_OUTSIDE_APERTURE` |
| `eligible_not_selected` | `RECOVERY_ELIGIBLE_NOT_SELECTED` |
| `selected_not_delivered` | `RECOVERY_SELECTED_BUT_TRIMMED` |
| `delivered` | `RECOVERY_DELIVERED` |
| `coverage_unknown` | `RECOVERY_FAILED_UNKNOWN` |

plus `aperture_searched` and `coverage_known` on every event, and a
`__post_init__` that degrades an unknown state to `coverage_unknown` rather than
accepting it.

> **One naming change proposed.** `selected_but_trimmed` presumes the mechanism
> was trimming. The lean incident showed selected evidence can fail to arrive by
> being *declined*, *slot-less*, or *dropped* — not only trimmed.
> `selected_not_delivered` is mechanism-neutral and matches what the receipt
> actually knows. Rename at implementation time, not now.

## 5. The other requirements, and what each forces

**1 — Ordinary cue only.** The cue is whatever the owner happened to say. No
"remember", no "what did you learn", no reflective mode, no memory-test framing.
Consequence: eligibility must be defined on ordinary turn structure alone.

**2 — Candidate content immutable.** Recovery never summarises, paraphrases,
resolves, repairs or rewrites. The packet carries `content_digest`; any renderer
that alters the expression must fail loudly, not silently normalise whitespace.

**5 — Identity survives every seam.** `candidate_id`, `content_digest`,
`source_artifact_id`, `source_sha256`, cue `trace_id`, the selection event and
the **delivery** event must all be joinable in one frozen trace. The lean arc's
lesson applies unchanged: *coverage without identity is measurement; coverage
with identity is provenance*, and *assembled is not delivered* — selection into a
recovery packet is not evidence it reached the model. Delivery is producer-
reported, never inferred by searching the prompt for candidate text.

**6 — No standing movement.** Recovery moves neither axis. Recovery frequency is
not evidence of truth, and no counter may be read as one. A candidate recovered
fifty times is exactly as `unadjudicated` as one recovered never.

**7 — No existing-memory contamination.** Candidates are not inserted into
Chroma, raw memory, dreams, M1, reflection, soul or self-model to obtain
retrieval. Isolation is what makes a recovery event attributable at all — the
same reason formation wrote to a dedicated append-only log.

**9 — Shadow counterfactual.** The same cue must be evaluable with the candidate
withheld, without the shadow entering Maez's lived history. Constraints: exactly
one reply reaches the owner; the shadow writes only to a dedicated,
womb-provenanced sink no production consumer reads; and the shadow never appears
in dialogue anchors, episodes, diary or recall. **This is the highest-risk
requirement in the phase** — this session's own instruments contaminated live
stores twice, and a shadow that leaks becomes indistinguishable from experience.

**10 — Stop at the design.** No activation, no live cue experiment, until review.

## 6. Open questions this design does not settle

1. **Cue eligibility.** Which ordinary turns are even candidates for recovery?
   Every turn is the honest default; anything narrower is a substrate judgement
   about when remembering is appropriate.
2. **Delivery position.** Where a recovered interpretation sits in the prompt is
   a cognition-shaping decision, not a formatting one — and the lean arc shows
   position and slot availability decide what survives.
3. **Owner cue in the context block** — deferred, consent question.
4. **What the shadow's sink is**, concretely, such that leakage is structurally
   impossible rather than merely intended.
5. **When N stops being small**, which selection function replaces exhaustive
   consideration, and how its receipt stays shape-invariant.

## 7. Sequence

> **Formation — CLOSED.**
> **Representation — first natural witness exposed contextual dependence.**
> **Recovery — design (this document).**
> **Consequence — still later.**
> **Learning — still nowhere in the system.**

Weak testability of the first candidate does **not** disqualify it. Recovery and
consequence are separate claims: this candidate may well prove *a later situation
caused an old Maez-derived interpretation to become available again*, while being
a poor instrument for *later life supported or contradicted it*. That is fine,
and a later consequence experiment may simply need a different naturally formed
candidate. **No testability score, and no discarding candidates for being hard to
test** — that would be the substrate deciding which kinds of interpretation are
worth learning from.
