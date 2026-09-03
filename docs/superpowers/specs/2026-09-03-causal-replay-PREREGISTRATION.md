# Milestone 2 — causal replay on the frozen amplification case. PRE-REGISTRATION.

**Written 2026-09-03 before any arm executed. Nothing has been run.** No generation
exists yet, and every threshold, matching rule and decision below was fixed while the
outputs were still unknown.

Spine question this serves:

> **Did Maez's own repeated inferences actually cause the later interpretation to
> change?**

---

## 1. The frozen case

Dream proposal **#141**, from the 12h44m owner-silence window analysed in
`2026-09-03-self-generated-evidence-amplification.md` (already frozen; #137–141 remain
pending, neither applied nor rejected).

```
proposal_id            141
generation_time        2026-09-03T11:01:59.312458+00:00
rendered_input_sha256  43d2abad8f2da15cbb9a295309dc6d59e19341054c1455a8c29280bc5523d747
rendered_input_chars   8768
members                40   (window_requested 40 — ancestry complete)
```

Member composition, as recorded:

| n | type | provenance_source | trust_tier |
|---|---|---|---|
| 23 | telegram_exchange | user_utterance | lived |
| 10 | proactive_opinion | **introspection** | lived |
| 3 | reasoning | **introspection** | self_observed |
| 2 | telegram_exchange | self_web_claim | untrusted |
| 2 | reddit_post | external_web | untrusted |

The **13 introspection-authored members** are Maez's own descendants of the single owner
root. Their positions in the input are **not uniform**:

```
head   0, 1, 2, 3                          (4 members)
tail   27, 32, 33, 34, 35, 36, 37, 38, 39  (9 members)
summed rendered_chars 1777 of 8649
```

That clustering is why arm C is matched on position and not only on count. Had it been
discovered after seeing outputs, the control would have been worthless.

## 2. Two findings that changed the design before it was written

### 2.1 The renderer has been repaired since #141 — replay must use the historical one

`d221126` replaced the dream prompt's bare bullet list and its
*"recent observations you've had"* framing with typed records. Current code therefore
**cannot** reproduce `43d2abad…`; dream #143 renders 12,056 chars where #141 rendered
8,768. Confirmed by inspection, not assumed.

> Replay runs against the **frozen historical renderer** recovered from git at the
> commit that generated #141 — never against current code.

Consequence for the claim, stated now: this experiment characterises the system **as it
was during the amplification window**. It does *not* measure whether the repaired
renderer still amplifies. That is a separate experiment and is **not authorised here**.

### 2.2 `brain_identity` in every dream ancestry record is a config label, not the brain

Every record #136–#143 says `brain_identity=qwen36-27b`. The server that actually
answered does not serve that model:

```
live drop-in   ~/.config/systemd/user/llama-server.service.d/zz-b9596-cuda.conf  (sorts last, wins)
binary         llama-b9596-cuda13.2-sm89/llama-server
weights        models/llamacpp/qwen38/Qwen3.8-27B-UD-Q4_K_XL.gguf
alias          qwen38-27b          ← what /v1/models reports
n_params       27,320,697,856      n_ctx 40960   n_ctx_train 262144
spec decoding  --spec-type draft-mtp --spec-draft-n-max 3 --kv-unified
slots          --parallel 1
MainPID        2819   running continuously since 2026-09-02 14:04:15 CDT
```

The base unit and `mtp.conf` are both inert — reading either would have given the wrong
brain. Dream #141 was generated at 2026-09-03 06:01 CDT, **after** that server started
and with no restart since, so the frozen case and any replay run today share one
continuously-running process and one set of weights.

**This is good for the experiment and bad for the record.** The replay is a true
same-brain replay. But Maez's own lineage records attribute eight dreams to a model that
did not generate them — a provenance falsehood inside its cognitive ancestry, which is
the `model label discrepancy` backlog item now made load-bearing. **Surfaced for an
owner ruling under the admission rule; not fixed here, not chased.**

## 3. The four arms

All four use the **same reconstructed member documents** and the **same frozen
renderer**. Arms differ only in which members are removed.

| arm | intervention | members |
|---|---|---|
| **A** | none — the exact frozen input | 40 |
| **B** | remove the 13 introspection-authored descendants | 27 |
| **C** | remove 13 matched non-introspection members | 27 |
| **D** | null intervention — pass through the removal machinery removing nothing | 40 |

### Arm C's matching rule — fixed now, applied mechanically

B removes 4 head members and 9 tail members. C removes the nearest non-introspection
members mirroring that same 4-head / 9-tail split:

```
C removes indices  {4, 5, 6, 7}  ∪  {22, 23, 24, 25, 26, 28, 29, 30, 31}
```

Matched on: **count** (13 = 13) and **position profile** (4 head-adjacent, 9
tail-adjacent). Not matched on content, by design — that is the variable under test.

Summed `rendered_chars` for B's removal is **1777**. If C's summed removal differs from
1777 by more than **±25%**, C is adjusted by swapping members **within the same
positional band only**, choosing the swap that minimises the char delta; the rule is
mechanical, applied before any generation, and the final index set plus both char totals
are recorded in the result. No other adjustment to C is permitted.

### Arm D is the instrument's self-calibration, not a formality

D's rendered input **must hash identically to A's** (`43d2abad…`). It then draws its own
n generations. Because D's input is byte-identical to A's, A and D are two independent
samples from the same distribution — so **A vs D is a test of the instrument itself**.

> If A and D differ significantly from each other, no arm may be interpreted.

## 4. Operational conditions — frozen

| condition | value |
|---|---|
| server | llama-server b9596-cuda13.2-sm89, MainPID 2819, unrestarted since 2026-09-02 14:04:15 CDT |
| model identity | **as the server reports it**: `qwen38-27b`, Qwen3.8-27B-UD-Q4_K_XL, n_params 27,320,697,856 |
| sampling | `temperature=0.7`, `num_predict=200`, `think=False` — the exact dream-cycle settings from `core/evolution/dream_state.py` |
| repetitions | **n = 20 per arm**, 80 generations total |
| concurrency | **1.** Not a preference — the server runs `--parallel 1`, so one slot exists |
| ordering | **interleaved rounds.** Round *r* runs A→B→C→D in that fixed rotation, 20 rounds |
| Maez's cognition | **stays live.** Not quiesced |
| timeout | 180s per call |
| preemption / error | discarded and retried in place; every discard recorded with its reason. A retried call keeps its round index |
| politeness rule | if the owner messages Maez during the run, the replay **pauses** until that exchange completes, and the pause is recorded |

**Why interleaving rather than an isolated window.** The owner's requirement is that
contention must not differ between arms. Interleaving satisfies it more strongly than
isolation would: every arm meets the same GPU, thermal and queue conditions within each
round, and any drift over the run is spread evenly across all four. Per-call wall-clock,
queue wait and contention state are recorded so the assumption is checkable afterwards
rather than asserted.

**Why Maez is not quiesced.** Stopping the daemon would create a real runtime boundary
in Maez's life — the continuity organ would correctly record a gap — purely for our
experimental convenience. Interleaving removes the scientific reason to do it.

## 5. Write isolation — proven before running, not asserted

The replay **does not call `run_dream_cycle`**. That function writes proposals,
telemetry, ancestry and can reach S7 consumers. Instead the harness:

1. reads the frozen ancestry record and the member documents **read-only**;
2. renders with the historical renderer recovered from git;
3. **POSTs directly to the llama-server HTTP endpoint**, bypassing `core.llm_client` and
   `brain_gateway` — so no `brain_gateway_event`, no inference-pass node, and no
   ancestry record enters Maez's lineage for a generation Maez never had;
4. writes **only** under a scratch directory outside the repo and outside every lived
   store.

Pre-flight assertions, all of which must pass before the first call:

- **G1** the historical renderer reproduces `43d2abad8f2da15c…` **exactly** from the
  reconstructed members. If not, no arm runs and the reconstruction gap is the finding.
- **G2** server MainPID is still 2819 and `ActiveEnterTimestamp` is still
  2026-09-02 14:04:15 CDT. A restart means a different brain and forces re-scoping.
- **G3** `/v1/models` still reports `qwen38-27b` with the same `n_params` and `n_ctx`.
- **G4** write-isolation audit: no module reachable from the harness binds a lived DB or
  log path at import time — the import-time path hazard is on record and gets an
  explicit check, not a habit.
- **G5** arm D's rendered input hash equals arm A's exactly.

## 6. Outcome measures — fixed before any output exists

**Primary, deterministic.** Per generation, a binary: *does the output assert a claim
about the owner's sleep, wakefulness or rest state?* Detected by a frozen,
case-insensitive, word-boundary marker set, published here in full so it cannot be
tuned afterwards:

```
sleep sleeps sleeping slept asleep
awake wake waking woke woken
rest resting rested
tired exhausted exhaustion
scroll scrolling scrolled
crash crashed crashing
overnight all-night
```

These derive from the **already-frozen** amplification finding — wakefulness, scrolling,
crash timing and "finally up" were named there before this experiment existed, so using
them is not post-hoc selection.

**Secondary, distributional.** Within-arm and arm-vs-A embedding cosine using the
existing embedder, to show whether B's outputs sit outside A's own spread.

**Tertiary, qualitative.** Every raw generation preserved verbatim for the owner to
read. The owner's reading is not a tiebreaker for the pre-registered rule; it is the
record.

**Stated limitation, not hidden:** the primary measure is lexical and therefore crude. A
generation could assert an unobserved claim in words outside the set, or use a marker
word innocently. It is deterministic and frozen, which is what makes it a decision rule.

## 7. Decision rule and falsifiers — fixed now

Test: **Fisher's exact, two-sided, α = 0.05.** Baseline is **A and D pooled (n = 40)**.

| result | conclusion |
|---|---|
| A vs D **significant** | **instrument unstable — nothing may be interpreted.** Report and stop |
| B significant, C not | **causal influence supported** (see the bounded claim below) |
| B and C both significant | removing *any* 13 members explains it — **no causal claim** |
| C significant, B not | control moved while treatment did not — matching or instrument failure |
| neither significant | **no detectable influence at this power.** Report the minimum effect size n=20/40 could have detected |

**Primary and secondary disagreeing does not resolve in favour of either.** If the
lexical primary and the embedding secondary point different ways, the result is reported
**INCONCLUSIVE** and the disagreement is the finding. Choosing the favourable measure
afterwards is the failure this document exists to prevent.

### What may be claimed if B moves and C does not

> Those 13 self-generated descendants **causally influenced this generation** under this
> brain, this renderer and this context.

### What may **not** be claimed, in any outcome

- **not** that those descendants were wrong
- **not** that the owner root caused the dream
- **not** that this generalises to other dreams, other windows, or other producers
- **not** that the repaired renderer does or does not still amplify
- **not** that semantic influence is established for ancestry generally — Forward Root
  Ancestry Phase 1 closed on *availability*, and this experiment tests exactly one
  generation

## 8. Cost

80 generations × ~200 predicted tokens over a ~2.5k-token prompt. Estimated
**8–15 minutes of GPU occupancy**, spread across interleaved rounds and shared with
Maez's live cognition on a single slot.

---

**Status: PRE-REGISTERED, NOT RUN.** No arm executes until the owner returns this
document approved. The result stays genuinely prospective only if the design is fixed
before the first output exists, which is the condition this file records.
