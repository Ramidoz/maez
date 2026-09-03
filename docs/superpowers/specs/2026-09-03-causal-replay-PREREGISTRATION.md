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

---

# AMENDMENT 1 — owner ruling, 2026-09-03. Still not run.

Appended before any arm executed and before any generation existed. The original
sections above stand as written; this amendment corrects two of them and answers one
verification question. Nothing below was informed by an output, because there are none.

## A. G1 was **not** whole-model-visible-input identity. Corrected.

The owner asked me to confirm it. It did not hold, and the check found why.

`core/evolution/dream_state.py` passes **`rendered_input=joined`** to the ancestry
builder. `joined` is the records block only:

```
8,649  summed member rendered_chars
  119  separators — 40 members × "- " and newline
─────
8,768  = rendered_input_chars, exactly
```

So `43d2abad…` pins **the data and nothing else**. It does not cover the prompt
scaffold, the message structure, or the wire payload. A replay that matched only this
hash could have used any framing at all and still passed the gate.

**Recorded as a finding on the ancestry organ itself:** a dream's model-visible input is
not hashed anywhere. The pass-level organ already solves this — `_start_llamacpp_stream`
computes `wire_input_sha256`, *"the exact bytes the server was handed"* — but dreams go
through the OpenAI-compatible path, which computes no such hash. **Logged to the
backlog. Not built now** — the owner authorised two narrow amendments and no further
architecture work.

**G1 is replaced by a three-part identity, all three required:**

- **G1a — data.** The reconstructed records block hashes to
  `43d2abad8f2da15cbb9a295309dc6d59e19341054c1455a8c29280bc5523d747` exactly. If the
  member documents cannot be recovered, no arm runs and the reconstruction gap is the
  finding.
- **G1b — framing.** The scaffold is taken verbatim from
  `d526914:core/evolution/dream_state.py`, including the historical line *"Review these
  recent observations you've had about his work, his system, his patterns:"* and the
  historical `joined = "\n".join(f"- {d[:300]}" for d in docs)`. Verified: `d526914` is
  the last commit before 2026-09-03T11:01:59Z, and the only later commits touching that
  file are `d221126` and `ab76fd0`, both after the dream.
- **G1c — wire.** The payload is reconstructed to the production shape
  `{"model", "messages": [one user message], "temperature": 0.7, "max_tokens": 200,
  "chat_template_kwargs": {"enable_thinking": false}}`, and **the sha256 of the complete
  wire body is computed at pre-flight and appended to this document before the first
  generation.** One hash then pins the entire model-visible input.

That final append happens while zero outputs exist, so it is prospective in the sense
that matters.

## B. Arm D's calibration is now mechanical. Seeds are supported — probed, not assumed.

The endpoint honours `seed`. Probed on the live server before writing this:

```
same seed 4242, twice   65f5a5a696ae05b8   65f5a5a696ae05b8   identical
different seed 99       3c36bc5492859779                      differs
no seed, twice          e500daafa64588f3   12489115655e19cc   differs
```

Speculative decoding (`--spec-type draft-mtp`) does not break it. The production path
sends **no** seed — `core/routing/llm_client.py` has no such field — so this is a
replay-harness addition, and the prompt bytes are unaffected by it.

**Twenty seeds, derived from the frozen case so they cannot be shopped:**
`seed_i = int(sha256(f"{rendered_input_sha256}:{i}")[:8], 16)`, for i = 1..20.

```
4136341566   787285972  1348898523  1778622855  2941765790
 665147294   316786853  3217099452  2258621732  2385857567
 703669936  1641836016  1329085287  3987484983  1262544775
1900378643  2181267928  3560511737  3140480315  4122702977
```

**Round *i* uses seed *i* for all four arms:** `seed_i → A B C D`. A and D then share
both input bytes and sampling seed; B and C become paired interventions under common
random numbers.

### The A/D criterion, stated numerically

> **Primary: `A_i` must equal `D_i` byte-for-byte in 20 of 20 rounds.**

The probe used a short prompt and 40 tokens; the experiment uses a ~2.5k-token prompt
and 200 tokens. This gate therefore **tests** determinism on the real workload rather
than assuming the probe generalises.

If fewer than 20/20 match, the paired-determinism assumption has failed. The mismatch
count is reported, the paired analysis is abandoned, and the fallback applies:

> **Fallback: A vs D on the primary measure must satisfy Fisher exact two-sided
> `p > 0.05` **and** `|rate_A − rate_D| ≤ 0.15`.** If that also fails, no arm is
> interpreted.

### Consequence: the analysis is paired

With common random numbers, the primary test becomes **McNemar's exact test** on the 20
paired binary outcomes `(A_i, B_i)`, and separately `(A_i, C_i)`; α = 0.05, two-sided.
This is more powerful than the unpaired Fisher test in §7, which becomes the fallback if
pairing fails. **Every other rule in §7 is unchanged** — the outcome table, the bounded
claim, and the INCONCLUSIVE rule on primary/secondary disagreement all still govern.

## C. The secondary measure's embedder, frozen

From `memory/embedding_contract.json`, hash-pinned:

```
provider     chromadb.default            function   ONNXMiniLM_L6_V2
model        all-MiniLM-L6-v2            dimension  384
metric       cosine                      truncation 256 tokens
onnx_tar_gz_sha256  913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3
model_onnx_sha256   4f148ba8ae9c2c7fbee4af2b132db8d06c6a6545b47fc83bbb98c3d22b8393e6
```

The known embedder-truncation backlog item does **not** bite here: generations are
capped at `max_tokens=200`, inside the 256-token window, so no output is truncated
before embedding. Checked, not assumed.

## D. The provenance seam is closed; replay anatomy is untouched

`210240e` extends the existing `model_served` concept — already defined in
`core/cognition/cognitive_ancestry.py` and already populated on the llama.cpp streaming
path — to the OpenAI-compatible path the dream cycle uses. The dream record now carries
`model_served` **beside** `brain_identity`, not in place of it. Empty means unknown and
is never backfilled.

**Records #136–#143 are not rewritten.** History stays append-only, and the frozen
replay case is untouched: process continuity (MainPID 2819, unrestarted since
2026-09-02 14:04:15 CDT, covering #141 at 06:01 CDT) is independent evidence that the
same Qwen3.8 server generated the frozen dream and will perform the replay.

Activated by restarting `maez.service` only — **`llama-server` was deliberately not
restarted**, so G2's MainPID 2819 still holds. Verified after activation.

## E. The bounded claim, restated because the renderer discovery sharpens it

If B beats both controls, the result is about **the historical dream mechanism that
actually existed during the amplification episode** — not "Maez's dream system"
generally. The current provenance-aware renderer gets **neither credit nor blame** from
this experiment.

---

**Status: PRE-REGISTERED AND AMENDED. NOT RUN.** Awaiting the owner's approval to
execute, at which point pre-flight runs G1a–G1c, G2–G5, appends the whole-wire-input
hash, and only then begins round 1.

---

# PRE-FLIGHT RESULT — appended before round 1, zero generations in existence

```
G1a data block          PASS  43d2abad8f2da15cbb9a2953…  40/40 members recovered,
                              every content_sha256 matched, block byte-exact
G1b historical scaffold PASS  6/6 fragments verbatim in d526914
G1c whole wire          sha256 08f13a85f04c351c4c7733157ac7fb77ca1ce11c2087ca08fa95890695578272
                              (seedless payload)  prompt 9,350 = scaffold 582 + data 8,768
G2  brain continuity    PASS  pid=2819 since Wed 2026-09-02 14:04:15 CDT
G3  served model        PASS  qwen38-27b  n_params=27,320,697,856  n_ctx=40,960
G4  write isolation     PASS  no lived import; every write under scratch
G5  D ≡ A input         PASS  both 43d2abad8f2da15c…
                              arm sizes A=40 B=27 C=27 D=40
```

**The wire is `08f13a85…`.** Per the owner's ruling this is a **code-faithful
reconstruction of the #141 historical dream mechanism**, not a byte-exact full-prompt
replay: #141 recorded no whole-wire hash, so no artifact can prove it received these
exact bytes. What is established is that the data block is byte-exact to the historical
hash, the scaffold is verbatim from the code state that existed at the time, the brain is
the same resident process, and the complete request was frozen before any outcome existed.

## Arm C required the pre-registered swap, and could not be char-matched

Original positional C removed 3,252 chars against B's 1,777 — an 83% delta, over the 25%
tolerance, so the pre-registered swap rule fired. Bands were formalised at pre-flight as
the natural midpoint (`head < 20`, `tail ≥ 20`), preserving the 4-head / 9-tail split,
and the minimising subset was chosen exhaustively:

```
C = {5, 8, 13, 14, 20, 21, 22, 23, 24, 25, 26, 28, 29}    2,943 chars
```

**The minimum achievable delta is 65.6%. C cannot be char-matched to B**, and the reason
is itself a finding:

```
introspection members  avg ~137 chars   (13 members, 1,777 total)
everything else        avg ~271 chars   (27 members; 17 of 27 hit the 300-char cap)
```

Maez's self-authored records are **systematically shorter** than owner-authored ones.
No subset of 13 non-introspection members can match their bulk.

**The residual runs in the conservative direction.** C removes 66% *more* text than B.
If the bulkier perturbation fails to move the output while the lighter, targeted one
does, that strengthens the causal reading rather than weakening it. Recorded as a stated
imbalance, not repaired away — repairing it would have meant abandoning either the count
match or the position match, both of which were pre-registered.

## One interrupted first launch, no data used

The harness was first launched in the foreground and killed by a 2-minute shell timeout
mid-run. **No output was read and no generation was inspected**; the run was restarted
from round 1 with the file overwritten. Recorded because a discarded run is only
legitimate if it was discarded blind, and this one was.
