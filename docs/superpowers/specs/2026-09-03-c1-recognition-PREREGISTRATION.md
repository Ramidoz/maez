# Milestone 4 — C1 Recognition. PRE-REGISTRATION. Not implemented.

Written 2026-09-03 after Milestone 3 closed structurally (`67274c7`). **No code exists.**
C1 is **shadow / non-cognitive**: no historical interpretation reaches the model.

> **What causes something happening now to evoke a particular old interpretation,
> without the substrate deciding what it means?**

## 0. The constraint that shapes everything — the candidate store holds one item

C0 is **live** (`MAEZ_PHASE2BC0_APERTURE_ENABLED=1` in `config/.env` — invisible in
`/proc/<pid>/environ`, so the daemon's real state had to be read from the dotenv, not the
shell). Across **95 aperture receipts**:

```
candidate_count        1
coverage_known         complete (by exhaustion)
enumerated_at_stage    downstream_of_finalised_reply
```

> **Recognition cannot be evaluated over a population of one.** Any recognizer trivially
> "recognizes" the only thing present, and the false-positive rate is unmeasurable.

C0's own docstring already anticipated the second half of this: it runs *downstream of
the finalised reply*, so it proves the store's contents and that nothing entered
cognition — **it does not prove a search ran before cognition, because no such seam
exists yet.**

C1 therefore does **two separable things**, and only the first is evaluable today:

| | |
|---|---|
| **C1-a — recognition over lived memory** | evaluate recognizers against Maez's real memory corpus (tens of thousands of rows), shadow-only. Evaluable **now** |
| **C1-b — the pre-cognition seam** | move enumeration from downstream-of-reply to the pre-planner percept. Needs its own witness, and is **not** delivery |

Neither is delivery. **C1-b moving the seam is not authorisation to put text in a
prompt.**

## 1. The ground-truth problem, and a resolution that does not beg the question

If a model or an embedding decides which past artifact *should* have been evoked, the
answer is built into the evaluation — the same failure class as *the substrate must not
decide semantic relations*.

**Ground truth must be human-generated and prospective.** Three admissible sources, all
mechanical:

| source | how it is established | why it is not question-begging |
|---|---|---|
| **owner back-reference** | the owner's *next* message explicitly names an earlier topic/entity by exact string identity | the owner did it, not us, and it happened **after** the cue |
| **structural thread link** | same conversation thread id, or an exact shared proper-noun token | string identity, never similarity |
| **held-out future** | the recognizer nominates a past artifact that the owner's own subsequent turn then references | prospective; no judgment of "relevance" by anyone |

**Inadmissible as ground truth:** embedding similarity, an LLM judge, my reading of what
seems related, or anything the recognizer under test could also compute.

Consequence, stated now: this ground truth is **sparse and biased toward explicit
reference**. It cannot score subtle evocation, and C1 will therefore under-measure
exactly the phenomenon that matters most. That is a stated limitation, not a defect to
paper over.

## 2. Competing recognizers — instruments, not architecture

All compete behind one fixed aperture and are swappable, per *fix the aperture first,
make selection the swappable part behind it*:

| # | recognizer | note |
|---|---|---|
| R-dense | dense embedding similarity | the **baseline everything must beat**; frozen `all-MiniLM-L6-v2`, hashes pinned |
| R-lex | lexical / BM25-style overlap | cheap, no learned component |
| R-hybrid | dense + lexical fusion | fixed fusion rule, pre-registered |
| R-encode | encoding-context recognition | matches state-at-encoding against state-now |
| R-temporal | temporal contiguity / recency | tests how much is explained by *when* alone |
| R-graph | spreading activation over the ancestry graph | uses `root_ancestry` + `revision_ancestry` edges already built |
| R-self | Maez-native shadow nomination | Maez proposes; **recorded, never trusted**, and never ground truth |

> **They compete as recognizers. None of them becomes "the memory architecture."**

## 3. False-positive controls — pre-registered, and the point of the whole design

A recognizer that nominates plausibly for everything has learned nothing.

- **Matched-cue control.** Every real cue is paired with a **time-matched cue from an
  unrelated episode**. A recognizer must nominate the ground-truth artifact more often
  for the real cue than the control. Overlap without discrimination is the null result.
- **Shuffled-time control.** Cue timestamps permuted; any recognizer whose score survives
  shuffling was reading recency, not recognition.
- **Empty-cue control.** A contentless cue must nominate nothing above floor.
- **Population control.** Nomination rate against a corpus with the ground-truth artifact
  **removed** — measures fabrication pressure.

## 4. Metrics, fixed in advance

```
primary        precision@k and recall@k against human-generated ground truth, k ∈ {1,5,20}
discrimination Δ = (hit rate on real cue) − (hit rate on matched control cue)
                   a recognizer with Δ ≈ 0 is reported as NO DISCRIMINATION regardless of raw precision
secondary      nomination overlap between recognizers (are they finding the same things?)
```

**No recognizer is declared a winner on precision alone.** Δ governs. Ties and
near-ties are reported as ties — the report decides, not a preferred mechanism.

## 5. The nomination / delivery boundary — hard

```
C1 nominates       artifact IDENTITIES + digests + recognizer scores
C1 never returns   candidate TEXT into anything model-visible
```

Inherited verbatim from C0: *exhaustive search ≠ exhaustive exposure*. There is no
selector-implies-delivery path, and receipts keep C0's honest state fields
(`selection_state`, `delivery_state`) rather than implying an act that did not occur.

### R10, inherited as a hard future delivery invariant

> Once C1 delivery becomes real, **an artifact with known revision ancestry may not be
> delivered as a pristine standalone claim while its revision envelope is silently
> omitted.**

C1 does not deliver, so it discharges this cheaply and checkably: every nomination
records `has_revision_ancestry` (a lookup against `revision_ancestry.jsonl`, no
composition, no envelope rendering). A later delivery milestone must then prove the
envelope travelled. **Building the lookup is not building delivery.**

```
candidate + revision envelope travel together        NEVER   candidate alone → cognition
```

## 6. Frozen evaluation cases

Selected **before any recognizer runs**, by the mechanical ground-truth rules in §1, from
Maez's existing lived corpus. Each case is frozen as:

```
cue_artifact_id + content hash · cue timestamp
ground_truth_artifact_ids + hashes · which §1 rule established it
matched_control_cue_id + hash
```

Case identities are published in an amendment **before generation of any nomination**,
exactly as Runs 2–3 published seeds and arm indices.

## 7. Explicit non-goals

Not built, not implied: model-visible delivery of any historical text · a prompt change
of any kind · promotion, ranking into cognition, belief update or identity adoption ·
consequence recording · treating R-self's nominations as truth or as ground truth ·
declaring any recognizer "the memory system" · closing C1-b's seam move as if it were
delivery.

## Falsifiers

C1 fails if: ground truth is established by anything the recognizer could itself compute ·
a recognizer is declared best on precision with Δ ≈ 0 · candidate text reaches a model
context · a nomination with revision ancestry is recorded without that fact · the
seam move is reported as delivery · evaluation cases are chosen after seeing nominations.

---

**Status: PRE-REGISTERED. NOT IMPLEMENTED. Awaiting authorisation.**
