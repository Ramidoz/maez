# Dream→Soul archaeology — read-only findings

2026-08-31. Eight questions, three parallel read-only sweeps, verified
against runtime paths and stored evidence. **Nothing was approved,
rejected, applied, written, enabled or repaired.** Dreams #124-127 remain
`pending`. No fix is proposed in this pass.

## Classification

> ## B — UNREVIEWED GOVERNANCE ASYMMETRY

The routes differ, and no evidence shows the difference was ruled.

- **Chronology:** the dream→soul apply path is tracked from `921d2af3`
  (2026-04-12) and was being repaired on 2026-04-22. ADR 0030 was
  ratified `bfbfb95c` (2026-05-14). S7 gating was bolted onto the
  existing dream route on 2026-05-18 — **four days after** the ADR. The
  route predates the decision by a month.
- **ADR 0030 never mentions dreams.** Zero occurrences of "dream" in
  `docs/adr/0030-*`; its spec and council review likewise.
- **Two documents DO review dream→soul** — the D22 bypass table
  (`docs/slices/s7-operator-user-role-boundary/spec.md:901`) and the S7
  ceremony bridge design — but both rule on **write authority**, never
  on ADR 0030's **content-provenance** invariant. Authority and
  provenance are different questions.
- **June 29 explicitly scoped it out:** "Other, unrelated soul-write
  paths, if any, are untouched and out of scope."

**A is unsupported** — no document weighs owner+S7 against invariant 23
and finds it sufficient. **D is too weak** — the archaeology is not
silent, it is consistently negative. **C is refuted** by Q1: the routes
are not input-identical, so the asymmetry is material (below).

One agent cited THIS repository's own 2026-08-31 lineage document as
"decisive negative" evidence. That is circular — recording a question as
open is not evidence about historical intent — and was discounted. B
stands on the independent chronology, the proven-negative searches, and
the June 29 scoping language.

## The eight answers

**Q1 — Dream inputs: PROVEN.** `dream_state.py:449` calls
`memory.recent_raw(n=40)`, which is a bare Chroma `get()` against the
`raw_archive` collection — **no `where` clause, no ordering by kind, no
predicate on `trust_tier`, `provenance_source` or `consent_posture`**.
The pool it draws from: `reasoning` 39,889, `reddit_post` 2,828,
`telegram_exchange` 1,455, plus wondering/proactive rows; by tier,
`lived` 8,918, **`untrusted` 2,332**. So raw owner dialogue, Maez's own
speech, and untrusted scraped web text are in one undifferentiated pool
feeding an organ that proposes soul edits. Reflections, lived episodes
and M1 pointers live in other stores and are NOT reachable.

**Q2 — #124 ancestry: PARTIAL.** Absence is PROVEN: `_store_proposal`
inserts only `(created_at, insight, status, proposal_type)`; no ancestry
column exists anywhere; no sidecar; no other store references dream ids;
the prompt is never logged. The 40-row input window was reconstructed
forensically from log ordering plus `inputs_count=40` — inference, not a
stored record, and marked as such.

**Q3 — Authorship at generation time: PROVEN LOST.** The metadata exists
on the rows and `recent_raw` returns it; `dream_state.py` then discards
it — `grep -c metadata core/evolution/dream_state.py` = **0**. The
prompt is `"\n".join(f"- {d[:300]}" for d in docs)`: undifferentiated
bullets, no role marker, no tier annotation. The only authorship signal
is whatever was baked into the document string at write time.

**And the 300-character truncation is asymmetric.** Turn documents are
stored as `"the owner (surface): …\nMaez: …"`, so the owner's half comes
first and Maez's half is cut. In the reconstructed #124 window, 17 of 40
rows had `Maez:` beyond char 300 or absent. Rows of type `reasoning` and
`proactive_opinion` — Maez's own speech — carry no marker at all and
render identically to owner text.

**Q4 — Proposal-store provenance: PROVEN ABSENT.** 10 columns, 5
populated for #124. No source ids, no window bound, no timestamp range,
no prompt or input digest. The S7 bridge hashes `{proposal_id, insight}`
— binding to the TEXT, not to the evidence. The proposal is
epistemically detached the moment it is written.

**Q5 — Application semantics: PROVEN.** Durable bytes are
`"\n\n" + "[<write-time>] " + "[DREAM] " + <insight verbatim>`. No
attribution, no proposal id, no evidence reference. The timestamp is the
write clock. `apply_section_edit_proposal` is worse: it discards the
insight from the durable text entirely and replaces a section body raw,
with no marker at all.

**Q6 — Approval aperture: PROVEN.** The owner approves an id, not bytes.
`/apply_dream <id>` never re-displays the text. Neither `[DREAM]` nor
the timestamp appears in any surface. **And the owner is shown
`audited_insight` while the write consumes the unaudited
`prop["insight"]`** — if the audit rewrites, approved text and written
text differ.

**Q7 — Standing after application: PROVEN COLLAPSE.** See below.

**Q8 — Governance intent: see the classification.**

## The finding that outranks the governance question

> ## STANDING PROVENANCE COLLAPSE

A dream write is perfectly authorized and epistemically anonymous.

- The `[DREAM]` marker has **two producers and zero consumers** —
  no parser, no filter, no prompt branch, no ranking path reads it. It is
  a decorative substring, forgeable by any Tier-0 `write_soul_note`.
- **No ratification metadata is written at all**: proposal id, creation
  time, approval time, approver identity, S7 request/artifact id all
  terminate before the note. `append_soul_note` has no parameter to
  carry them.
- `self_card` distinguishes `soul.base` from `soul.local`, but that is a
  LAYER marker, not a STANDING marker — applied dreams and autonomous
  self-analysis notes share `soul.local` and render identically. The
  main prompt path calls `current_soul()`, which byte-concatenates base
  and local; after that the boundary is unrecoverable.

**Observed, not hypothetical.** `config/soul.local.md.bak-20260609-171945`
contains the same material as the April `[DREAM]`-marked lines, rewritten
as undifferentiated first-person prose: `grep -c "\[DREAM\]"` = **0**. A
consolidation pass erased the only marker, irreversibly from inside.

**The starkest artifact:** 11 rows read `status='applied'` with
`applied_at` set, and `config/soul.local.md` is **0 bytes**. The
ratification events survive in a mutable SQLite column, pointing at text
that no longer exists in the live soul.

### Why this outranks governance

Identical durable text can arise from **earned standing** (an
interpretation that survived consequence) or **granted standing** (an
interpretation the owner approved), and the organism cannot tell which.
That makes the consolidation experiment unfalsifiable in exactly the way
Phase 2A was built to prevent: a lesson that survived life and a lesson
that was ratified would score the same.

> **When an interpretation changes epistemic category, the substrate
> does not currently preserve how it acquired that standing.**

## Prior art — seen, diagnosed, filed

`docs/2026-07-02-deep-substrate-audit-and-additions.md` already found
this, two months ago:

- **F5** — "The dream-loop's brake is owner attention, not structure…
  habitual approval would let LLM-authored narrative compound into
  identity with no structural dampener. **→ watch**"
- **F3** — "Nothing currently converts *lived relational experience*
  into *self* except the owner-gated dream trickle."
- **F6** — "Maez does not remember being corrected… Growth without
  memory of error is not growth."

The consolidation lineage rediscovered F6 from scratch; this archaeology
rediscovered F5. Both were correctly diagnosed and filed as watch items.

**A fourth census category is therefore warranted**, beside missing
joins, broken anatomy and deliberate protections:

> **Findings that were seen, correctly diagnosed, and filed rather than
> decided.** These are indistinguishable from unknown problems until
> someone re-reads the audit, and they cost the same to rediscover.

## Open, deliberately not repaired

No fix proposed. The obvious repairs — carrying ancestry into the
proposal, threading ratification metadata into the soul note, filtering
untrusted tiers out of the dream pool, showing the exact bytes at
approval, fixing the audited/unaudited divergence, making the truncation
symmetric — are each a separate ruling, and several touch the boundary
between machinery and content that this lineage exists to protect.
