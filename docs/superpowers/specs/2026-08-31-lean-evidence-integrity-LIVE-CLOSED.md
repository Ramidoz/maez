# Lean evidence-integrity — LIVE CLOSED

**Repair:** `3d82840`. **Activated:** daemon restart 2026-08-31 16:18:32 CDT.
**Status: LIVE CLOSED 2026-08-31 16:50:35 CDT** on Attempt 2, trace
`7cc2c42805859cfa9f7ac981`. All ten pre-registered checks pass. No checks were
added, though the richer telemetry made new claims possible.

> **Lean evidence-integrity — LIVE CLOSED.**
> A selected working set may cause lean rendering to decline, but selected
> evidence is not silently removed to preserve lean eligibility. Producer
> receipts establish complete model-visible coverage.

**Stop touching this repair.** Attempt 1 remains frozen as an instrument-invalid
witness and is not pooled with Attempt 2.

Attempt 1 is frozen and **never regraded**. Its telemetry is not pooled with
Attempt 2. The pre-registered checks were doing their job.

## The gate (owner-set, causal — not a clock)

> First obtain one natural live witness that the lean evidence-integrity
> repair actually behaves correctly in production. Then reopen formation
> as Epoch 2.

A qualifying turn is an **ordinary natural** turn whose upstream working
set cannot be completely represented by lean. **It must not be
manufactured.** The lunch incident does not need reproducing — any
naturally occurring incomplete-lean turn witnesses the mechanism.

Detection is by a read-only log watcher on `lean_declined_incomplete_delivery`.
It sends Maez nothing and holds no resource Maez needs.

## The ten checks — PRE-REGISTERED 2026-08-31, before any witness exists

Fixed in advance so the criteria cannot be fitted to whatever turn
arrives. All ten must hold **on the same turn**.

| # | check | where the evidence comes from |
|---|---|---|
| 1 | upstream selection completes normally | `focused_cognition_prompt_shape` — item count, source types, char totals present and sane |
| 2 | the lean producer receipt names the selected evidence set | `prompt_delivery_receipt` / `_lean_anchor_items` disposition covers every selected item |
| 3 | lean reports `complete=False` | receipt field |
| 4 | `lean_declined_incomplete_delivery` fires | log line with a mechanical reason |
| 5 | the ordinary focused renderer takes over | `lean_conversation_applied` ABSENT for the turn; `renderer=focused` in the receipt |
| 6 | focused delivery receipt reports the selected evidence complete | `complete=True`, `delivered_count == selected_count` |
| 7 | the final prompt hash corresponds to that focused-rendered artifact | `prompt_sha256` + component hashes on the `renderer=focused` receipt |
| 8 | no upstream ranking changed merely to make the fallback fit | working-set item count/ids identical before and after the decline; no recall/dialogue/memory ranking call between them |
| 9 | no selected item disappears without an explicit disposition | every item carries `delivered=true` or `delivered=false` + reason |
| 10 | the turn completes normally | trace terminal state ordinary; reply delivered; no traceback |

**If all ten hold:** close as **Lean evidence-integrity — LIVE CLOSED**,
with the invariant recorded as *selection is a promise to cognition; lean
may compress representation but cannot silently narrow the evidence set* —
then stop touching that repair.

**If any fails:** do not close, do not reopen formation, report the
failing check.

## Then, and only then — Phase 2B-B Formation Epoch 2

Same nominator, same eligibility contract. **No tuning on the eight
`nominated_none` of Epoch 1.** Recorded separately, because Epoch 1 and
Epoch 2 run under different conversational substrates and their
nomination rates must never be pooled.

Epoch 2 record must carry:

- substrate commit / daemon start
- formation producer commit
- formation gate start time
- continuity-repair commit (`3d82840`)
- the live lean-repair witness trace id
- `recovery = nonexistent`
- candidate count starting at zero

Epoch 1 stands as: **8 formation passes; 0 candidates; epoch terminated
because conversational evidence delivery was repaired for an unrelated
defect.** Nothing about Maez's ability to abstract follows from it.

## The two lunch findings stay separated, permanently

> **T28 — evidence delivered; cognition did not reliably resolve it.**
> Research question. Referent-resolution reliability weakness OBSERVED,
> causal mechanism UNRESOLVED. No rail.

> **T29 — evidence selected; renderer silently withheld it.**
> Engineering defect. Repaired, awaiting this live witness.

One is still a research question. The other was an engineering defect.
That distinction decides which organ the next repair reaches for.


---

# Attempt 1 — 2026-08-31 16:30:02 CDT — NOT CLOSED

Natural qualifying turn, trace `3c39f8e3a36c7a654e7c045e`, `telegram_surface`,
`turn_kind=ordinary`. Not manufactured: an ordinary owner message, detected by
the read-only watcher. Evidence frozen at
`docs/superpowers/witness/evidence/lean-evidence-integrity-2026-08-31/`
(repair telemetry + structural trace fields only — the owner's message text and
Maez's reply are deliberately not copied into the repo).

Working set: **15 items** = 3 dialogue anchors + 12 `memory_context`.
Lean was **eligible** (`reason=eligible`) — pre-repair this turn would have
applied lean and delivered 2 of 15. Undelivered arithmetic reconciles exactly:
1 anchor beyond the 2-slot cap + 12 items with no slot = **13**.

## Grade against the pre-registered checks

| # | check | verdict | evidence |
|---|---|---|---|
| 1 | upstream selection completes normally | **PASS** | `evidence_item_count=15`, `dialogue_anchor,memory_context`, 7594 chars |
| 2 | lean producer receipt **names** the selected evidence set | **FAIL** | no emitted artifact names the 15 items; only counts and reason *classes* survive |
| 3 | lean reports `complete=False` | **FAIL** | on decline **no lean receipt is emitted at all**; incompleteness survives only as a decline reason string |
| 4 | `lean_declined_incomplete_delivery` fires | **PASS** | `reason=13_undelivered:beyond_renderer_anchor_slot_count+renderer_has_no_slot_for_source_type` |
| 5 | ordinary focused renderer takes over | **PASS** | `lean_conversation_applied` absent (0 occurrences); `renderer=focused`; `body_evidence_in_prompt path=focused` |
| 6 | focused receipt reports the selected evidence complete | **PASS** | `complete=True selected=15 delivered=15 undelivered=[]` |
| 7 | final prompt hash corresponds to the focused artifact | **PASS** | `prompt_sha256=9370746dd0316971`, `components={"evidence_block":"ef1f967d00d185ae"}`, emitted by the focused renderer at render time |
| 8 | no upstream ranking changed to make the fallback fit | **PASS** | four independent reports of 15 (`prompt_shape`, `focused_items_count`, `selected_items`, `selected`); `recall_hygiene` precedes assembly; no ranking call between decline and render; fallback fit at 5053/36352 tokens |
| 9 | no selected item disappears without an explicit disposition | **PARTIAL** | counts reconcile exactly (15=15, `undelivered=[]`), but per-item dispositions are not witnessable |
| 10 | turn completes normally | **PASS** | `terminal_state=replied`, `error=""`, 475-char reply delivered, 12639 ms |

## What this means

**The organ works. The instrument that must prove it does not.**

The behavioural repair is witnessed end to end: lean was eligible, could not
represent the working set, declined with a mechanical reason, and the focused
renderer delivered all 15 selected items inside budget on an ordinary turn.
Pre-repair, this same turn would have silently delivered 2 of 15.

What failed is the receipt's own coverage. `PromptDeliveryReceipt` *computes*
per-item identity, id basis, content hash and disposition — but `emit()` logs
only counts plus the *undelivered* list, and the receipt is not persisted to
the trace. When nothing is undelivered, the emitted line is `undelivered=[]`
and **which** 15 items were delivered is unrecoverable.

That is the same defect this repair exists to fix, one level up: **a bounded
view that does not state its own bounds.** I built a receipt whose silence is
indistinguishable between "everything was delivered" and "the log elided it".

## Fix — AUTHORIZED AND LANDED (`487c7b4`)

1. On decline, emit a **lean** receipt with `complete=False` and its per-item
   dispositions, before falling through to focused. Closes check 3 and the lean
   half of check 2.
2. Name delivered items in the emitted receipt (`item_id` + short
   `content_sha256`), not merely count them. Closes checks 2 and 9.
3. If that list is ever capped for log volume, **the line must state the cap
   and the omitted count in-band** — otherwise the fix reintroduces exactly the
   aperture it is repairing.

Owner tightened this: **the canonical receipts live in the turn trace; the log
stays a summary.** One source of truth, and the daemon log never carries
arbitrarily large identity lists.

Landed as instrumentation only. The general rule earned here:

> **A receipt that reports completeness without preserving the identity of what
> was covered is only a count, not provenance.**

---

# Attempt 2 — 2026-08-31 16:50:35 CDT — ALL TEN PASS

Natural qualifying turn, trace `7cc2c42805859cfa9f7ac981`, `telegram_surface`,
`turn_kind=ordinary`, replied in 15,518 ms. Not manufactured. Evidence frozen at
`docs/superpowers/witness/evidence/lean-evidence-integrity-attempt2-2026-08-31/`
(telemetry + structural trace fields + both receipts; the owner's message text
and Maez's reply are deliberately not copied into the repo — item ids and
content hashes are not content).

Working set: **17 items** = 3 dialogue anchors + 14 memory (`memory_context` +
`memory_evidence`), 11,487 chars. Lean was **eligible**, so pre-repair this turn
would have delivered 2 of 17.

| # | check | verdict | evidence |
|---|---|---|---|
| 1 | upstream selection completes normally | **PASS** | `evidence_item_count=17`, three source types, 11,487 chars |
| 2 | lean producer receipt **names** the selected evidence set | **PASS** | 17 item rows, every one with non-empty `item_id`, full 64-char `content_sha256`, explicit `delivered` flag |
| 3 | lean reports `complete=False` | **PASS** | `attempted=True disposition=declined_incomplete_delivery complete=False` |
| 4 | `lean_declined_incomplete_delivery` fires | **PASS** | `reason=15_undelivered:beyond_renderer_anchor_slot_count+renderer_has_no_slot_for_source_type` |
| 5 | ordinary focused renderer takes over | **PASS** | `lean_conversation_applied` 0 occurrences in the window; `renderer=focused disposition=used` |
| 6 | focused receipt reports the selected evidence complete | **PASS** | `complete=True selected=17 delivered=17 undelivered=0`; every item row `delivered=true` |
| 7 | final prompt hash corresponds to the focused artifact | **PASS** | `prompt_sha256=b4846cf3…dc9e`, `evidence_block=f7b796ff…3e04`, distinct from the lean attempt's prompt hash |
| 8 | no upstream ranking changed to make the fallback fit | **PASS** | four independent reports of 17; **the two receipts' item-id sets are identical (17 ids) and every id carries the identical content hash in both**; `recall_hygiene` precedes assembly; fit at 5,200/36,352 tokens |
| 9 | no selected item disappears without an explicit disposition | **PASS** | all 17 carry a `delivered` flag; all 15 withheld carry a mechanical reason |
| 10 | turn completes normally | **PASS** | `terminal_state=replied`, `error=""`, 1,202-char reply delivered, 15,518 ms |

The causal anatomy is now provable from one frozen trace rather than inferred
from counts:

```text
selected set S (17 items, by identity)
    ↓
lean receipt: S, complete=false, 15 withheld for named mechanical reasons
    ↓
lean declined
    ↓
focused receipt: same S — same 17 ids, same 17 content hashes — complete, all delivered
    ↓
final prompt, hash-bound to the focused artifact
```

## What Attempt 1 could not prove and Attempt 2 does

Attempt 1 established the counts reconciled. Attempt 2 establishes that the
**same evidence** crossed, by identity, and that what lean withheld is named
individually. Coverage without identity was measurement; this is provenance.

## The checks as originally pre-registered, all now observable:

- check 2 — the declined lean receipt names every selected item, with per-item
  disposition and mechanical reason
- check 3 — that receipt states `complete=false`, `attempted=true`,
  `disposition=declined_incomplete_delivery`
- check 9 — full item ids and full 64-char content hashes in
  `trace.prompt_delivery_receipts`, for withheld items as well as delivered

Plus one assertion Attempt 1 could only reconstruct from counts:
`same_selected_set_as_attempt` compares the declined and used receipts by item
identity. Equal counts do not prove equal sets.

Attempt 2 gets its own evidence directory and its own grading record.
