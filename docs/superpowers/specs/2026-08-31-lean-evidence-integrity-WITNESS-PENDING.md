# Lean evidence-integrity — live witness PENDING

**Repair:** `3d82840`. **Activated:** daemon restart 2026-08-31 16:18:32 CDT.
**Status:** awaiting one natural qualifying turn. **Formation stays OFF until this closes.**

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
