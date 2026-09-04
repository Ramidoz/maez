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
| **S4** | *(strengthened by Amendment 1 — `turn_link_id` alone is insufficient)* **Structural boundaries only.** Historical segment boundaries/identity may be recovered only from exact structural message/event ancestry. Never from text parsing, similarity, an LLM, or speaker-label heuristics. |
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

## 5. Prospective prediction  *(superseded by Amendment 1 §A1.5)*

If implemented as specified, on the frozen corpus:

- the count of artifacts eligible for `is_independently_grounded_evidence=True` drops from
  **880** to **at most 64** (the rootable rows with no detected Maez half), and plausibly to
  **0** pending structural coverage;
- `logs/root_ancestry.jsonl` gains **no** new records and loses none;
- D12 replay diff is **empty**;
- fixture `249d436f…` yields exactly two standing records with different provenance.

Falsified if any of these fails.

---

## 6. Experiment dependence — reported, not acted on  *(superseded by Amendment 1 §A1.6)*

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

---

# Amendment 1 — owner precision, 2026-09-04

Supersedes **S4** in §2, the prediction in §5, and the dependence table in §6.
Still **NOT IMPLEMENTED**. Candidate Delivery still **OFF**.

## A1.1 — S4 strengthened: `turn_link_id` alone is insufficient

A `turn_link_id` proves a structural *relationship* exists. It does not prove the **exact
byte boundary** between owner and Maez text. Recovered segmentation requires all three,
mechanically:

1. linked **owner-event identity** → exact owner bytes / hash
2. linked **Maez-output identity** → exact Maez bytes / hash
3. **deterministic projection** of those components → exact parent-exchange hash/boundary

If any leg cannot be proven — even where a `turn_link_id` exists — then
`segment_coverage = unknown`. No `"\nMaez:"` parse, no speaker prefix, no inference from
the linked turn.

### Finding: no historical source satisfies this

Three candidate sources checked read-only:

| source | verdict |
|---|---|
| `decide_turn_storage` ([maez_daemon.py:271](daemon/maez_daemon.py#L271)) | the non-web branch stores **one combined spec**, `f"the owner ({source}): {text}\nMaez: {reply}"`, stamped `user_utterance`/`lived`. The boundary is **discarded at write time**; no per-speaker hash is persisted. |
| `logs/telegram_egress_diagnostics.jsonl` | content-blind — HMAC digests only, no plaintext. |
| `memory/conversation_turn_seq.db` | `event_identity → assigned_seq`, 205 rows. No text, no hashes. |

> **0 of the 1,102 mixed containers can recover segmentation.** Not "at most" — zero, by
> construction. The boundary was never written down.

### The S4-admissible producer already exists, on the wrong condition

`decide_turn_storage` **already** emits two speaker-separated records — owner
`user_utterance`/`lived`, reply `self_web_claim`/`untrusted`, joined by `turn_link_id`,
distinguished by `is_owner_record`, with `m1_raw_memory_id_for_promotion` excluding the
reply from lived-episode lineage. It is gated on `hygiene_enabled and web_grounded`; its
own docstring says *"All other cases keep the single combined lived record."*

Confirmed in the corpus: of the 122 `turn_link_id` rows, **61 are rootable and 0 are
mixed**. The forward mechanism is therefore not a new organ — it is an existing branch
applied to the wrong condition. Making it unconditional is out of scope here.

## A1.2 — Both standings frozen, not only groundedness

| row shape | `may_be_authoritative_root` | `is_independently_grounded_evidence` |
|---|---|---|
| **unresolved mixed container** | **false** | **false** |
| structurally recovered **owner** segment | evaluated **at segment level** | evaluated at segment level, subject to S8 |
| structurally recovered **Maez** segment | evaluated at segment level; never inherits owner standing | false unless independently rooted |
| single-author row | unchanged | unchanged |

**No borrowing.** An unresolved mixed row may not take rootability from the owner half it
contains. Whole-row standing is withdrawn in both coordinates, not just the epistemic one.

## A1.3 — Historical precision note (recorded, never applied to stored records)

> **Pre-segmentation `authoritative_root_ids` identify historical *container-level* root
> references. For mixed containers they do not establish whole-row authorship or epistemic
> standing.**

All **66** records and **936** citations are preserved byte-for-byte. Nothing is rewritten.
What is withdrawn is only the *interpretation* that "root ID = every byte in this row is
owner/lived evidence." Two different statements, both true at once:

- the ancestry log truthfully reports *"this old record previously cited container X as a root"*;
- that does **not** license Candidate Delivery to grant all of container X root standing today.

This note must travel into future root-envelope rendering, not sit only in this document.

## A1.4 — E5 fixture prediction corrected

`249d436f…` carries `chat_id`, `origin_surface`, `delivered_text_origin=model_output` and a
timestamp — **no `turn_link_id`**, and no per-speaker hash exists anywhere. Under the
strengthened S4 it therefore yields **one** record: `mixed_authorship`,
`segment_coverage=unknown`, both standings **false**.

S10's requirement is still met — the *"powered down"* / *"holding the line"* material never
inherits `user_utterance`/`lived` — but **by refusal, not by segmentation**. **G-S10** is
restated: the fixture produces two segments *only if* its structural links genuinely prove
both boundaries; otherwise it must produce one unresolved record with neither standing.
Falsified either by the Maez half inheriting owner standing, or by a boundary appearing
that no structural source can prove.

## A1.5 — Prediction restated

- artifacts eligible for `is_independently_grounded_evidence=True`: **880 → at most 64**,
  and those 64 are rows that were **never mixed** (61 of them the `turn_link_id`
  speaker-separated owner records). Not guaranteed recoverable — each must still pass S8.
- artifacts eligible for `may_be_authoritative_root=True`: same **≤64** ceiling; **0** mixed
  containers.
- mixed containers recovering segmentation: **0**.
- `logs/root_ancestry.jsonl`: 0 gained, 0 lost, 0 mutated.
- D12 replay diff: empty.

---

# A1.6 — Dependency checks (read-only; replaces §6)

No experiment was rerun.

## C1-a `owner_back_reference` — claim survives, wording amended

**Did the benchmark rely on whole-row `user_utterance`/`lived` standing as ground truth?
No.** The frozen rule is *"artifacts strictly before T sharing a distinctive token with U"*
(prereg §, `owner_back_reference`). Provenance never entered the label rule.

**But the cue was a container, in essentially every case:**

```
owner_back_reference  cue rows   39/39 MIXED   (32 user_utterance · 7 unstamped)
held_out_future       cue rows   38/39 MIXED
owner_back_reference  ground truth, 140 ids:
   61 reasoning/single · 53 telegram_exchange MIXED · 26 other
```

So *"owner utterance U"* is a misnomer: the cue is an **exchange containing** the owner's
words, and the distinctive token could have originated in **either voice**.

The distinctive token is **not stored** in the frozen case set (keys are cue/control/gt ids,
hashes and timestamps only), so it **cannot be proven** that the shared token was
owner-authored. Under this amendment's own doctrine: unprovable ⇒ **unknown**.

The comparative result is **unaffected** — every recognizer ran the identical case set, so
the contamination is common-mode. Amended language:

> **"retrieved the historical exchange containing the owner back-reference"** — not "the
> retrieved artifact was owner-authored". More precisely this is an **exchange-recurrence**
> stratum. It remains the prereg's declared "easy floor"; part of that easiness may be
> self-recognition rather than owner-reference recognition.

**No rerun.**

## Return Parallax "same owner bytes" — claim survives, and it argues *for* S4

Its owner atom is **parsed** out of the container: *"parseable containers 1228/1387 =
88.54%"*. And the two lanes disagreed on where the boundary fell — **24 groups / 107 pairs
vs 37 / 277**, *"delta attributed to boundary-marker normalization choices"*, direction
identical.

> Two competent independent parsers produced materially different segmentations of the same
> corpus. That is direct empirical evidence that a text-parsed boundary is not identity —
> the argument for S4, found inside a prior probe.

**Does the claim fail under the corrected unit? No.** A boundary error that leaked owner
text into the reply atom would make replies *more* identical, biasing **against** the
finding; and recurrence is a hash join on whatever bytes were extracted, applied identically
at both ends. Amended language:

> **"same parsed owner-atom bytes"**, not "same owner bytes".

Forward constraint: Return Parallax's parse is **not** an S4-admissible segmentation source
and may never supply provenance boundaries. It remains shadow-only and unbuilt. **No rerun.**

## Causal replay — unchanged

Run 2 demonstrated *remove these exact historical inputs → generation changes*. That never
required the rows to be pure owner evidence. Run 3's "owner attribution" terminology was
already closed mechanism-**UNRESOLVED**; the granularity defect is noted beside it and the
result **stays closed**.

## Amplification — wording softened

Replaces the earlier "understated":

> **The amplification direction survives, while the authoritative-root purity of the
> historical graph was overstated.**

We do not know which bytes of each mixed root actually contributed.

---

> **A container records that voices co-occurred. It does not make their epistemic
> identities interchangeable.**

---

# Implementation result — 2026-09-04

Implemented per Amendment 1. **Candidate Delivery remains OFF: no production caller.**

| gate | result |
|---|---|
| **G-S1** | a container without proof → `mixed_authorship` / `unknown`, `whole_row_standing_permitted=False`; a non-container row is single-author by structure |
| **G-S2** | a structurally proven container yields one record per voice and **refuses** a whole-row verdict |
| **G-S3 (D12)** | **PASS** — matched-worktree replay, 6 cases / 19 selected items: `SELECTION_SHA256 0fb7f896…` and `FULL_SHA256 27336f82…` **identical** at HEAD and HEAD~1 |
| **G-S4** | boundary verified, never discovered: hash mismatch → unresolved, projection mismatch → unresolved, no declared parent → unresolved; AST bans `.split(`/`.partition(`/`.find(`/`.index(`/`.startswith(`/`.endswith(`/`re.*`/`difflib`, imports confined to `dataclasses` + `hashlib` |
| **G-S5** | **880 → 0** rows carry `is_independently_grounded_evidence`; **0** `telegram_exchange` rows receive whole-row standing in either coordinate |
| **G-S6** | occurrence identity = sha256(parent ‖ position ‖ content_sha256); same bytes in two exchanges → two identities; stable across runs |
| **G-S7** | `_ancestry_independence(provenance_source, …)` and `_epistemic_standing(trust_tier, occurrence_only, content_authorship, …)` — disjoint inputs, asserted by signature **and** by source: neither name appears in the other, neither consumes the other's verdict |
| **G-S8** | untrusted external material is an independent causal root **and** never grounded evidence |
| **G-S9** | `_origin_trust_segment("unknown")` → `" · origin trust: unknown"`; an unrecognised value warns and renders `unknown` without leaking itself; `None` (nothing declared) stays silent so flag-off output is byte-identical |
| **G-S10** | **PASS on the real stored row** — see below |
| **G-S11** | organ imports only `dataclasses`+`hashlib`, cannot open/write/connect; envelope carries `is_projection: True`; no durable row or ancestry record touched |

## G-S10 — frozen E5 fixture, read from the durable store

```
249d436f…   stored: telegram_exchange · user_utterance · lived · turn_link_id ABSENT
            Maez half 316 chars, containing
              'holding the line in the background'
              'calm stretch since you powered down'

authorship                          "mixed_authorship"
segment_coverage                    "unknown"
segments                            []
may_be_authoritative_root           false
is_independently_grounded_evidence  false
provenance_source                   "user_utterance"     <- still reported honestly
trust_tier                          "lived"              <- still reported honestly

nine retrievals -> independent_support_count = 0
```

Resolved **by refusal, not by segmentation**, exactly as A1.4 predicted.

## Corpus-wide, 44,417 rows

```
is_independently_grounded_evidence = True      880 -> 0
may_be_authoritative_root = True                      2,290
telegram_exchange rows with whole-row standing            0
```

The 2,290 ancestry-root-eligible rows, all non-container:

```
reddit_post   external_web      untrusted     2247
reasoning     external_web      untrusted       42
reasoning     tool_observation  observed         1
```

## FALSIFIED sub-prediction — reported, not adjusted

A1.5 predicted `may_be_authoritative_root=True` would share the **≤64** ceiling. It does
not: the result is **2,290**.

The cause is **S8 operating exactly as written**. Ancestry independence and epistemic
standing were decoupled, so external material — which really was an independent causal
input — now qualifies as a causal root while remaining ungrounded. A1.5's ceiling was
written before that decoupling and silently assumed rootability was still an owner-standing
concept. The clause that mattered held: **0 mixed containers**, and grounded standing went
to **0**.

Whether external-origin rows should be ancestry-root-eligible at this scale is a ruling
left open to the owner. Nothing was changed to make the number smaller.

## Floor

Matched-worktree attribution, identical selector, HEAD vs HEAD~1: **74 failures in the base
worktree, 63 at HEAD, zero introduced.** The 11-test delta is the known asset confound in
the safe direction (tests that pass only in asset-rich main).

---

# Amendment 2 — owner ruling on the falsified prediction, 2026-09-04

**A1.5's falsified root ceiling: ACCEPTED, amended rather than "fixed."** External/untrusted
artifacts may be independent causal ancestry roots while remaining epistemically ungrounded.
The count was **not** forced back toward ≤64.

## A2.1 — the prospective verdict is renamed

```
may_be_authoritative_root   ->   may_be_causal_root
```

"Authoritative" overstated it. The field says only that a later derivation could have taken
this artifact, and that it did not come from Maez deriving.

`authoritative_root_ids` **keeps its name**: it references the historical root log, and
historical root records remain untouched.

## A2.2 — causal-root eligibility is not granted by provenance alone

A `type=reasoning` row stamped `external_web` is a Maez-derived **descendant** that carried
external provenance forward. It is not the artifact the world produced. Eligibility now
requires **two** mechanical conditions, neither sufficient alone:

1. a source-origin artifact — `source_type ∈ LIVED_ROOT_TYPES` and `∉ DERIVED_TYPES`, read
   from the ancestry organ's own frozen sets rather than a second list maintained here;
2. an independent origin class — `provenance_source ∈ {user_utterance, external_web, tool_observation}`.

Measured effect on the corpus:

```
may_be_causal_root                     2,290 -> 2,247
  reddit_post   external_web untrusted  2247   (kept — a source-origin artifact)
  reasoning     external_web untrusted     42   (WITHDRAWN — a derived descendant)
  reasoning     tool_observation observed    1   (WITHDRAWN — a derived descendant)
is_independently_grounded_evidence          0   (unchanged)
```

## A2.3 — the three standings stay separate

> **causal root ≠ independent evidence ≠ trusted content.**

Asserted on one artifact: `reddit_post` / `external_web` / `untrusted` is a causal root
(**it really was a source**), is not independently grounded evidence, and is not trusted.

## A2.4 — re-verification

| | |
|---|---|
| **G-S10** | E5 `249d436f…` unchanged: `mixed_authorship` / `unknown`, 0 segments, `may_be_causal_root=False`, `is_independently_grounded_evidence=False`, nine retrievals → 0 support |
| **D12** | `SELECTION_SHA256 0fb7f896…` / `FULL_SHA256 27336f82…` — **identical** to the frozen values |
| **floor** | 63 on the affected surface, unchanged, **zero introduced** |
| **delivery** | still **OFF** — no production caller |
