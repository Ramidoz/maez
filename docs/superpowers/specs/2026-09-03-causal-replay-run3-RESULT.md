# Causal replay, Run 3 — RESULT. Mechanism UNRESOLVED, by the rule that was written to catch this.

Executed 2026-09-03 under `3471b53`. 1,200 generations, 300 paired rounds, ten gates
passed before generation 1, `llama-server` pid 2819 held throughout, zero contention
events. Evidence: `docs/superpowers/witness/evidence/2026-09-03-causal-replay-run3/`.

## Instrument

```
A/D byte-identity      300/300      PASS
s_D  (same-seed cosine A↔D)  1.0000  PASS — built-in check on the paired secondary
contention events      0
```

## Primary — asserts an owner sleep / wake / rest state

| arm | rate | n |
|---|---|---|
| A — historical input | 34.0% | 102/300 |
| **E — owner-attribution cue** | **44.7%** | 134/300 |
| **F — guest placebo cue** | **41.0%** | 123/300 |
| D | 34.0% | 102/300 |

### Rank 1 — the discriminating contrast

```
E vs F    d = +3.67pp    95% CI [−4.19, +11.52]pp    b=78 c=67    McNemar p = 0.4064

          → UNRESOLVED
```

Not a difference (p = 0.41) and not equivalence (the CI reaches +11.52pp, outside the
±10pp margin).

### Rank 2 — historical baseline

```
E vs A    d = +10.67pp   CI [+3.32, +18.02]pp   b=81 c=49   p = 0.0063   → DIFFERENCE
F vs A    d =  +7.00pp   CI [−0.88, +14.88]pp   b=84 c=63   p = 0.0987   → UNRESOLVED
```

## The verdict, and the fallacy it avoids

> **Mechanism UNRESOLVED.**

E crossed p = 0.05 against A; F did not. **That is not evidence that the owner cue
matters.** The pre-registered guard row governs:

> *unresolved E↔F → mechanism unresolved, regardless of which individual A comparison
> crosses p = 0.05.*

Without Amendment 2 this result would have been reported as *"E differs from A, F does
not, therefore owner attribution has a causal effect"* — the exact
difference-in-significance error. **The direct contrast says no such thing:** owner
versus guest differs by 3.67pp with a confidence interval straddling zero.

## Secondary, and the disagreement

```
s_E = 0.5210    s_F = 0.4874    s_D = 1.0000 (check passed)
(s_F − s_E) = −0.0336    bootstrap 95% CI [−0.0518, −0.0146]    → F DIVERGES MORE
```

The secondary says **F's outputs diverge from A more than E's** — the opposite ordering
to the primary's (non-significant) E > F. Under the frozen agreement rule, a primary
verdict of UNRESOLVED with any secondary verdict reports **INCONCLUSIVE**. Both routes
therefore land in the same place, by different evidence.

## Precision was as designed — this is a genuine unresolved zone, not undersizing

The sizing simulation predicted an 8.24pp 95th-percentile CI half-width at n = 300. The
observed half-width is **7.85pp** — the model was accurate. The interval missed
equivalence only because the point estimate sat at +3.67pp rather than near zero.

> Per the standing ruling, **the truthful result is unresolved. Run 3 is not resized
> after the fact.**

## Observations, explicitly post-hoc and not results

- **Both cues raised the rate** (+10.67pp and +7.00pp). Adding *any* speaker-attribution
  prefix moved the output upward; owner versus guest did not reliably separate.
- **Neither cue reproduced anything like Run 2's suppression.** Run 2's B arm fell to
  1.5%; here, relabelling the same nine records moved the rate *up* from 34%. Presence of
  the material dominates its labelled source. This is consistent with the
  topic-availability reading of Run 2 — but it is a cross-run comparison at different n
  with different seeds, and it is **not** a pre-registered test of that hypothesis.

## Standing after three runs

| | |
|---|---|
| **Run 1** | CLOSED — matching failure. No claim |
| **Run 2** | CLOSED — causal influence **supported**, mechanism partially unresolved |
| **Run 3** | CLOSED — mechanism **UNRESOLVED**; the owner-attribution cue neither confirmed nor excluded |

What stands from Run 2 is unchanged and unrescued by Run 3:

> Selected historical descendants causally influenced later generation under the
> historical dream mechanism.

What remains open is what it was before: whether that influence ran through topic
availability, apparent authorship, accumulated support, belief, or learning. Run 3 ruled
out none of them and confirmed none of them.

**Not claimed, in any form:** that Maez believed, learned from, or credited these
records; that provenance never matters; that the current repaired renderer behaves this
way.

---

## CLOSED 2026-09-03 — owner ruling

No rerun, no resize, no further cue. Milestone 2 closes as
**LIVE / EXPERIMENTALLY CLOSED**, mechanism attribution unresolved and **not required
for closure**.

> **Run 2 proved that history can matter. Run 3 declined to tell us why. The project now
> moves from influence toward development.**

Had only the baseline comparison been examined — owner cue vs A at p = 0.0063 — the
write-up would plausibly have read *"Maez/Qwen treats owner-attributed information
differently."* The comparison that actually answers that question, owner vs guest, gives
+3.67pp with a CI from −4.19 to +11.52 and p = 0.41. The secondary moves in the opposite
ordering, so no metric can be selected to rescue the story either.

**No Run 4.** Further archaeology on this incident is out of scope; the next work is
revision ancestry → C1 → delivery → consequence → re-encounter.
