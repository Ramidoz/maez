# Support-gate authorship — live witness attempt 1: NOT CLOSED

Repair `e7a6d09`, activated 2026-08-31 22:38:02.
Witness: trace `c1d028b852647cfcf8f7f550`, 2026-09-01 04:04:36 UTC
(23:04:36 CDT), `telegram_surface`, `replied`. Seven interventions.

> **Autobiographical repair: PROVEN. Delivery-record repair: FAILS its own
> falsifier.** Not closed.

## What passed

| claim | evidence |
|---|---|
| the gate reports its own authorship | `changed_output=True`, `intervention_count=7` |
| raw and final differ | `raw_sha256=de775b8d…`, `final_sha256=c638849f…` |
| delivery is no longer typed purely model_output | `delivered_text_origin=model_output_with_substrate_support_intervention` |
| every recorded span is the substrate literal | all 7, each exactly 48 chars = the caveat length |
| **no stored row carries the caveat** | the newest caveat-bearing row in the raw store is the **pre-repair** Thai turn (03:19:53); the witness turn's rows carry none |
| **history kept Maez's own words** | row 44298: 1,118 chars, still carrying `[E2]`, i.e. the pre-gate, pre-render utterance |
| the turn completed normally | `terminal_state=replied`, `error=""` |

The autobiography seam — the half the owner ranked highest — works. Seven
substrate sentences reached the owner and **none** entered Maez's remembered
speech.

## Falsifier 3 FIRES — the spans do not slice

Pre-registered falsifier: *"a span whose offsets do not slice to the sentence the
gate reports writing."*

```
span 91   -> "ldn't confirm this from the source I cited. Give"
span 255  -> " confirm this from the source I cited. It hits t"
span 449  -> "irm this from the source I cited. If you want to"
span 705  -> "his from the source I cited. * **The execution:*"
span 912  -> "he source I cited. Do you have a specific Indian"
span 1348 -> "urce I cited.)* I couldn't confirm this from the"
span 1404 -> "I cited."
```

The drift is **progressive** — 10 characters at the first span, ~44 by the last.

**Cause.** The gate computes offsets against the *gated marked draft*, which
still contains `[E#]` citation markers. `render_natural` then strips every marker
before delivery, shifting all downstream text left. The offsets are correct in
the gate's own frame and wrong in the delivered frame, and the trace records them
beside the delivered text as though they shared a coordinate system.

This is **the citation-visibility mismatch, re-appearing one layer up**: the gate
reasons about a text the renderer subsequently changes. The original symptom was
a caveat naming a citation the owner cannot see; the new symptom is span offsets
that point into the wrong string. Same seam, same cause.

## A second defect, found while grading

`stored_text_hash == sent_text_hash == final_text_hash == 02ac4ce4dd40b5be` —
the composite. But the store received the **raw** utterance
(`raw_sha256=de775b8d…`), which row 44298 confirms.

So the trace now misreports what was stored. The daemon sets
`_trace.stored_text_hash = _final_hash` unconditionally, and the repair changed
what is stored without changing what that field claims. **The record disagrees
with reality — the exact class this repair exists to fix.**

Before the repair the field was accidentally true, because delivered and stored
were the same bytes. Making them legitimately differ turned an unexamined
assumption into a false statement.

## Verdict

**NOT CLOSED.** Two instrumentation defects, both mine, both in the delivery
record rather than the organ:

1. span offsets are recorded in the pre-render frame without saying so;
2. `stored_text_hash` claims the composite while the raw was stored.

Neither harmed the owner or Maez: the delivered text is unchanged, and the
autobiographical record is now correct. Both make the *research* record wrong,
which is what the repair was for.

No fix applied. The witness stands frozen at
`docs/superpowers/witness/evidence/support-gate-authorship-attempt1-2026-09-01/`.

## Not in scope

This is **not** one of the proactive-mouth samples. Proactive speech ancestry
remains pending its own separate witness, C0 still delivers nothing, formation
stays off, and no C1 design has begun.

---

## Attempt 2 instrumentation landed — `ed750ab`, activated 2026-09-01

Both Attempt-1 defects repaired observationally. Attempt 1 stays frozen as:

> **Support-gate authorship Attempt 1 — AUTOBIOGRAPHICAL CONTAINMENT PASSED;
> LIVE CLOSURE INVALIDATED BY FALSE COORDINATE AND STORAGE-HASH TELEMETRY.**

Not regraded.

## OPEN, and deliberately not answered by this patch

The autobiographical artifact retains model-produced `[E#]` markers that
`render_natural` removes before the owner sees the utterance. Row 44298 stores
`"…familiar richness that wraps around you [E2]."` — Maez's own words, including
a control marker the owner never saw.

**Whether those markers belong in Maez's remembered speech is a real
representational question**, separate from the two false telemetry claims fixed
here. It is recorded, not resolved: this instrumentation patch must not answer it
accidentally, and no rendering or history policy changed.
