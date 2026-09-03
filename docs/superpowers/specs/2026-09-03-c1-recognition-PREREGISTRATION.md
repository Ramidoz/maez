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

---

# AMENDMENT 1 — the frozen evaluation case set. No recognizer has run.

Appended before any C1 code exists. Case identities are published here so the set cannot
be adjusted after seeing nominations.

```
CASE-SET sha256   073f72253aff14acbad428fc1f1f8b1340628d155337d3b6587f3ab7e795c108
cases             78   (39 owner_back_reference · 39 held_out_future)
file              docs/superpowers/witness/evidence/2026-09-03-c1-caseset/frozen_cases.json
```

## A. `thread_id` ruling — the source does not exist, and is struck

Audited before use, as instructed. **The raw store has no `thread_id`, `conversation_id`
or episode field at all.** Its metadata keys are:

```
chroma:document · cycle · timestamp · type · wing · cpu_pct · gpu_pct · gpu_temp
ram_pct · snapshot_json · day_of_week · time_of_day · focus_level · screen_activity
next_event · cog_labels · cog_primary · cog_score · cog_topic · cog_topics
rohit_present · memory_phase
```

So the question was never whether thread membership was semantically assigned — **there
is no thread membership.** *Structural thread link is struck from the ground-truth
sources.*

Worth recording while there: `cog_topic`, `cog_topics`, `cog_labels`, `cog_primary` and
`cog_score` **are** cognition-derived labels. They are exactly "another recognizer in
disguise" and are **inadmissible as ground truth**, though a recognizer may use them as
an input if it declares doing so.

Surviving mechanically-independent fields: `timestamp` (a clock), `type` (assigned by the
producer path), and exact string identity in document text.

## B. Case construction — mechanical, published

Distinctive token = `[A-Za-z]{5,}`, lowercased, not in a frozen 40-word stoplist, with
**corpus document frequency between 2 and 8** (3,897 such tokens over 44,383 artifacts).

| rule | cue | ground truth | label established |
|---|---|---|---|
| **owner_back_reference** | owner utterance *U* at *T* | artifacts strictly before *T* sharing a distinctive token with *U* | at cue time |
| **held_out_future** | owner utterance *U* at *T* | artifacts strictly before *T* sharing a distinctive token with the owner's **next** utterance *U′*, where that token is **absent from *U*** | by a later owner turn |

Ground-truth set size is capped at 1–6 artifacts per case. Cases are **stratified evenly
across the cue timeline**, not taken first-come — an earlier greedy pass produced a
9-day cluster and was discarded before publication.

**Matched control cue:** a different calendar day, strictly before the cue, no
distinctive-token overlap with that case's ground truth, and **matched on time of day**
(circular). Result: **62 distinct controls across 78 cases**, circular time-of-day
|Δ| **median 155 s, p90 2,059 s, max 8,334 s**. An earlier pass reused a single control
80 times and was likewise discarded before publication.

```
cue date range                2026-04-21 → 2026-09-02
eligible corpus at cutoff     23,665 – 31,368 artifacts
```

## C. Temporal non-leakage — proven, not asserted

| check | result |
|---|---|
| **L1** every ground-truth artifact is strictly **before** its cue | PASS |
| **L2** every control cue is strictly **before** its cue | PASS |
| **L3** every held-out label source is strictly **after** its cue | PASS |
| **L4** the label source is never inside the candidate ground truth | PASS |
| **L5** `corpus_cutoff == cue_ts` for every case | PASS |

Each case records `cue_id · cue_ts · cue_sha · corpus_cutoff · label_source_id ·
label_known_at_cue_time · gt_ids · gt_sha · gt_ts · control_cue_id · control_cue_sha ·
control_cue_ts`.

> **A future owner turn may serve as the label for an earlier case. It may never enter
> the recognizer's candidate state.** For all 39 `held_out_future` cases the label source
> lies strictly after the cue and outside the candidate set, and the recognizer's corpus
> is truncated at `corpus_cutoff`. The future labels the past; it never helps retrieve it.

A per-run gate will re-assert L1–L5 plus *no candidate offered to any recognizer has
`ts >= corpus_cutoff`*, and stop the run rather than repair around a failure.

## D. Known bias, kept prominent

> **C1's first benchmark measures explicit, independently grounded reminding. It does not
> yet prove the subtle associative evocation we ultimately care about.**

Both rules key on exact rare-token identity, which by construction favours lexical and
dense recognizers. `owner_back_reference` shares its token with the cue itself and is the
**easy floor**; `held_out_future` deliberately excludes the token from the cue and is the
harder half. Neither can score evocation that leaves no lexical trace. This is a
trustworthy floor before the genuinely difficult cases — not the phenomenon itself.

## E. Result language, fixed now

At most:

> *under this frozen evaluation set, recognizer X discriminated true cues from matched
> controls better than dense retrieval.*

Never:

> *this is how Maez remembers.*

**C1 is a bakeoff for a recognition organ, not a referendum on the architecture of
memory.** No winner is promoted live merely because it wins the benchmark.

---

# AMENDMENT 2 — reporting rules. Frozen before the first recognizer runs.

No case-set change, no architecture change. Analysis hygiene only.

## R-A. Strata are reported separately, always beside the pooled number

The two rules measure materially different difficulty. A recognizer must not look good
overall by dominating the lexical easy half while doing nothing on the hard half.

```
owner_back_reference    real hit · control hit · Δ
held_out_future         real hit · control hit · Δ        <- never buried
pooled                  real hit · control hit · Δ
```

`held_out_future` is printed **adjacent to** pooled in every report, never in a footnote.

## R-B. "X beat dense retrieval" requires a corrected paired test

With seven mechanisms, one can lead by noise. Raw scores for all seven are always shown;
this rule constrains only the stronger claim.

```
statistic     Δ_X − Δ_dense , paired per case
interval      paired bootstrap, 10,000 resamples over cases, 95% CI
correction    Holm–Bonferroni across the 6 non-dense recognizers, per stratum
claim         "X beat dense retrieval" ONLY if the corrected interval excludes 0
otherwise     reported as "not separated from dense retrieval at this n"
```

A recognizer with the largest observed Δ but an interval covering 0 is reported as
**leading, not separated**.

## Preserved unchanged

Corpus ends at the cue · future owner turns label cases but never enter recognition ·
`cog_*` may be a **declared** recognizer input but never truth · Maez-native nomination
competes with no privileged standing · C1-a is corpus recognition · C1-b proves the same
search can occur from the real pre-planner percept · **no candidate text reaches any
model** · moving the seam is not delivery · `has_revision_ancestry` is recorded, not
rendered · R10 waits for the delivery milestone.

**No recognizer is selected or activated live on this benchmark.**

## An anatomical fact worth preserving, not a defect finding

> Maez currently has **no durable structural notion of a conversational thread** in the
> raw life record.

Not fixed during C1. It may matter later for episodic reconstruction. Recorded as
anatomy, not as a defect.

## What this milestone can establish

> **Some mechanism can discriminate when an old experience should be nominated from when
> a matched cue should not evoke it.**

Not *"Maez remembered."* That word becomes justified only after nomination crosses into
cognition and we prove what follows.
