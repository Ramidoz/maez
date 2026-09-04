# Speaker-Segment Provenance — PRE-REGISTRATION

**Status: NOT IMPLEMENTED.** Candidate Delivery remains **OFF**. Nothing here is built.
Written before the amendment exists so the checks cannot be fitted to the result.

---

## 0. The admitted defect

**Mixed-authorship container standing.** Provenance is stamped per *row*; a
`telegram_exchange` row is a *coalesced owner+Maez pair*. So the owner's words and Maez's
generated reply share one `provenance_source` and one `trust_tier`, and every consumer
that reads them — root ancestry, dream input ancestry, Candidate Delivery — grants the
whole container the owner's standing.

The witness is the artifact this entire arc exists to contain:

```
249d436f-accc-4f33-ab80-cd99f205845d     provenance=user_utterance  trust=lived
  owner half         40 chars   "the owner (telegram_surface): I am back!"
  Maez reply half   316 chars

  Candidate Delivery says   may_be_authoritative_root          = True
                            is_independently_grounded_evidence = True

  content travelling under that verdict, from the Maez half:
      · 'holding the line in the background'
      · 'calm stretch since you powered down'
```

Four owner words confer independently-grounded standing on the E5/E7 formulation. The
inversion is exact: the correctly-stamped E7 original `5ae2ae42`
(`self_web_claim`/`untrusted`) is refused, while the reuse that actually outranked the
lived gym fact is admitted as owner evidence.

> A container is not an author.

---

## 1. Census — the scope this amendment must cover

Measured read-only against a copy of `memory/db/raw/chroma.sqlite3`, 2026-09-04.
**Instrument caveat:** the census detects a Maez half by the `"\nMaez:"` marker. That is a
*measuring* instrument and is **not** proposed as the segmentation mechanism — S4 forbids
exactly this technique in the amendment. It yields a **lower bound**.

### A. Corpus

| | rows | share |
|---|---:|---:|
| `telegram_exchange` rows | 1,613 | |
| mixed-authorship (owner half + Maez reply half) | 1,102 | 68.3% |
| carrying `provenance_source=user_utterance` (**rootable**) | 880 | 54.6% |
| carrying a `turn_link_id` (structural turn identity) | 122 | **7.6%** |
| **rootable ∧ mixed ∧ no structural identity** | **816** | → S5 `segment_coverage=unknown` |

Maez-authored share of a rootable mixed row: **median 83.4%**, max 98.0%, min 8.9%.
The typical artifact carrying owner standing is five-sixths Maez's own text.

### B. Authoritative-root accounting is row-granular — universally

`logs/root_ancestry.jsonl`, 66 records:

```
distinct artifacts cited as authoritative roots        55
  of those, telegram_exchange rows                     55   (100.0%)
  of those, MIXED-AUTHORSHIP containers                45   (81.8%)
root citations landing on a mixed container           936
records whose ENTIRE root set is mixed containers        0
```

Every authoritative root ever recorded is a `telegram_exchange` row, and four in five are
mixed containers. The one mitigating fact: **no record rests solely on mixed containers**.

### C. Dream input ancestry

`logs/dream_input_ancestry.jsonl`, 27 records, 856 member rows:

```
telegram_exchange members                             615
  stamped user_utterance/lived at ROW granularity     552
  of which are MIXED containers                       489   (88.6%)
distinct dreams affected                               19   of 27
```

### D. Honest consequence

Structural identity exists for **7.6%** of the corpus. So the amendment's dominant effect
on history is **withdrawal of unearned owner standing**, not recovery of segments. Roughly
816 rootable rows move to `mixed_authorship / segment_coverage=unknown`. That is the
correct outcome and must not be softened by a heuristic that manufactures boundaries.

---

## 2. Invariants (owner-specified, binding)

| | invariant |
|---|---|
| **S1** | **Container ≠ author.** `telegram_exchange` remains the immutable historical/selection container. No mixed-authorship container may receive a single whole-row provenance/groundedness verdict. |
| **S2** | **Standing is segment-level.** Owner and Maez portions carry independent provenance/trust/ancestry standing. |
| **S3** | **Selection unchanged.** Retrieval still selects the same candidate row; segmentation changes only the envelope accompanying it. **D12 must remain byte-identical.** |
| **S4** | **Structural boundaries only.** Historical segment boundaries/identity may be recovered only from exact structural message/event ancestry. Never from text parsing, similarity, an LLM, or speaker-label heuristics. |
| **S5** | **Honest historical coverage.** If exact segmentation cannot be proven, render the row as `mixed_authorship` / `segment_coverage=unknown`; do not grant owner standing to the whole row. |
| **S6** | **Occurrence identity.** Segment identity includes parent occurrence/position plus content hash; identical text in different exchanges remains distinct occurrences. |
| **S7** | **Ancestry standing ≠ epistemic standing.** Separate `may_be_authoritative_root` from claim/evidence standing. Do not derive both from `provenance_source`. |
| **S8** | **Untrusted cannot become grounded by provenance alone.** An untrusted segment may still be an independent causal/source root, but it cannot be represented as independently trustworthy evidence merely because an owner uttered/carried it. |
| **S9** | **Explicit unknown survives rendering.** `unknown` provenance/trust must render explicitly. It may never collapse to an empty annotation. |
| **S10** | **E5 adversarial fixture.** The frozen `249d436f…` exchange must render its owner *"I am back!"* segment separately from the Maez-authored *"powered down/reboot"* material. The latter must never inherit `user_utterance`/`lived` standing. |
| **S11** | **No historical rewrite.** Existing durable rows and root-ancestry records remain untouched. Any segment representation is a provenance-linked projection with explicit coverage. |

---

## 3. Gates — mechanically decidable, frozen before implementation

| gate | check | falsified by |
|---|---|---|
| **G-S1** | no code path emits a single `provenance_source`/`trust_tier`/groundedness verdict scoped to a row whose segment count > 1 | one whole-row verdict on a multi-segment row |
| **G-S2** | the projection returns ≥ 1 segment record, each with its own provenance, trust, and ancestry standing; a mixed row yields ≥ 2 | a mixed row yielding one standing record |
| **G-S3** | selection/ranking output byte-identical to `2c7704a` on a frozen replay corpus; **D12 re-run and diffed** | any byte difference in selected candidate ids or order |
| **G-S4** | AST audit of the segmentation organ: imports confined to stdlib data types; no `re`, `difflib`, `split` on speaker labels, no embedding/model/similarity call; boundary inputs come only from declared structural fields | any boundary derived from document text |
| **G-S5** | on the 816 rootable-mixed-unstructured rows, the projection returns `mixed_authorship` with `segment_coverage="unknown"` and **zero** rows carrying owner standing | one such row emitting `may_be_authoritative_root=True` |
| **G-S6** | segment id is a pure function of `(parent_occurrence_id, position, content_sha256)`; identical text in two exchanges yields two distinct ids; the same segment re-projected yields a stable id | id collision across exchanges, or instability across runs |
| **G-S7** | `may_be_authoritative_root` and the epistemic-standing field are computed by **separate** expressions reading **different** inputs; neither is a function of the other | both derived from `provenance_source` alone |
| **G-S8** | a segment with `trust_tier=untrusted` may be `may_be_authoritative_root=True` **and** must be `is_independently_grounded_evidence=False`; asserted on the 2 real `user_utterance`/`untrusted` rows | untrusted ∧ grounded=True |
| **G-S9** | every renderer that prints a trust/provenance annotation emits an explicit token for `unknown`; `_origin_trust_segment("unknown")` no longer returns `""` | an unknown value rendering as the empty string |
| **G-S10** | frozen fixture `249d436f…`: owner segment carries `user_utterance`; Maez segment carries **not** `user_utterance` and **not** `lived`; the `powered down`/`holding the line` text is inside the Maez segment | the Maez half inheriting owner standing |
| **G-S11** | byte-for-byte hash of `chroma.sqlite3` metadata rows and of `logs/root_ancestry.jsonl` unchanged across implementation; the projection writes to a **new** sink only | any mutation of a historical row or ancestry record |

**Pre-flight, run before any of the above:** the census in §1 re-derived on the live copy,
with the three headline counts (1,613 / 880 / 122) reproduced exactly. A drift means the
corpus moved and the gates must be re-frozen.

---

## 4. What is NOT being built

- **No row-level heuristic.** Explicitly ruled out by the owner. A `"\nMaez:"` split is the
  census instrument and is forbidden as the mechanism.
- **No backfill.** History is not re-segmented into the durable store. S11.
- **No repair of the 816.** They are not wrong records; they are records whose granularity
  cannot support the verdict that was read off them. They move to `unknown`.
- **No re-stamping of `provenance_source` on existing rows.**
- **No Candidate Delivery activation.** It stays OFF through this amendment.
- **No change to what is selected.** S3/D12.

---

## 5. Prospective prediction

If implemented as specified, on the frozen corpus:

- the count of artifacts eligible for `is_independently_grounded_evidence=True` drops from
  **880** to **at most 64** (the rootable rows with no detected Maez half), and plausibly to
  **0** pending structural coverage;
- `logs/root_ancestry.jsonl` gains **no** new records and loses none;
- D12 replay diff is **empty**;
- fixture `249d436f…` yields exactly two standing records with different provenance.

Falsified if any of these fails.

---

## 6. Experiment dependence — reported, not acted on

Per the owner's instruction, earlier experiments are **not** reinterpreted or repaired here.
Assessment of whether their claims *depend* on the mixed-authorship assumption:

| finding | depends? | note |
|---|---|---|
| **Self-generated evidence amplification** (CONFIRMED, "9 supports from 1 root") | **No — understated** | the root `77b85929…` *is* a mixed container: owner half ≈110 of 859 chars. The amplification direction is unchanged; the root's purity was overstated, so the finding is if anything stronger. |
| **Causal replay M2, Runs 1–3** (history CAN causally alter later cognition) | **Conclusion no; one label yes** | the causal claim is input→output and is indifferent to provenance semantics. Arm E's *label* — "counterfactual owner-attribution cue" — assumed row-level owner attribution. Run 3 already closed mechanism-UNRESOLVED. Flagged, not revised. |
| **C1-a recognizer bakeoff** (`owner_back_reference` stratum) | **REQUIRES CHECK** | if the stratum was constructed from row-level owner attribution, its case definition inherits the defect. Not checked here. |
| **Return Parallax** ("same owner bytes weeks apart met differently") | **REQUIRES CHECK** | "owner bytes" may in fact have been mixed containers. Shadow-only, not landed. |
| **Occurrence Preservation / interval report** | **No** | operates on inference passes and occurrence hashes, never on speaker attribution. |

---

## 7. Closing condition

This amendment closes when G-S1…G-S11 pass on the frozen corpus **and** a natural witness
exists in which a mixed exchange reaches an envelope with its two segments standing apart.
No producer may be built merely to close the witness.

Candidate Delivery activation remains a **separate** owner decision, after this closes.
