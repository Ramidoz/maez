# C1-b — LIVE CLOSED. Dream #148 — closure NOT relaxed. One falsified prediction.

Read-only inspection, 2026-09-04. No behavioural change.

## 1. C1-b — LIVE CLOSED

Six natural receipts after the receipt-integrity fix activated (`3ffd2d6`, 2026-09-04T00:14:23Z).
All eight standing conditions hold on **6/6**:

| # | condition | result |
|---|---|---|
| 1 | canonical `event_identity` | **PASS** — `update:259480373…378`, distinct and monotonic |
| 2 | percept hash joins the real inbound turn independently | **PASS** 6/6 |
| 3 | `enumerated_at_stage = pre_planner_percept` | **PASS** 6/6 |
| 4 | honest cutoff, no leakage | **PASS** — `cutoff == recorded_at`, **0 refusals**; nominated candidate dated 2026-08-31 predates every cutoff |
| 5 | nomination precedes the planner | **PASS** — 0.5–1.1 s ahead on every turn, and AST-proven structurally |
| 6 | no nominated content entered cognition | **PASS** — **0 of 49** inference passes reference the nominated id |
| 7 | armed live sink, not quarantined | **PASS** — 0 of 6 in the contaminated set |
| 8 | no self-referential persistence claim | **PASS** — the field is absent from all six |

> **C1-b — LIVE CLOSED: shadow recognition occurs at the real pre-cognition seam and
> remains non-delivering.**

Nomination quality is deliberately not assessed; C1-b tested **where** recognition runs.

## 2. Dream #148 — promoted, and predating the archive. Closure NOT relaxed.

```
#148  2026-09-04T04:15:32Z  members=40  output=579 chars  → ancestry record written
occurrence archive armed at 2026-09-04T04:42:30Z
```

**#148 was promoted** — a proposal and ancestry record exist, which is what filtered
dreams do not get. It therefore **cannot** satisfy the filtered-dream closure requirement,
and that requirement is **not relaxed**.

It also **predates the archive by 27 minutes**, so it has no occurrence row and no
promotion decision. That is correct: coverage begins at activation and nothing earlier is
implied recoverable.

```
promotion_decisions.jsonl   empty
dream passes since 04:42:30Z   none
```

> **Occurrence Preservation remains IMPLEMENTED + LIVE PARTIAL.** Closure still needs a
> dream that is *naturally filtered* after 04:42:30Z. It will not be manufactured.

## 3. A prediction of mine was falsified — reported, not fixed

`210240e` predicted: *"the next natural dream writes a record whose `model_served` reads
`qwen38-27b`."* Dream #148 records **`model_served = (unknown)`**.

**Cause, verified by AST:** `chat()`'s return carries `message`, `server_prompt_ms`,
`pass_id` — **no `model_served`**. I added the field only to `_chat_openai_compatible`'s
return, which is **not the path `dream_state` uses**. The truth exists one layer down —
the inference pass for that dream correctly records `model_served=qwen38-27b` — it simply
never reaches the dream ancestry record.

The failure mode is at least honest: the field renders **unknown**, never a false label,
exactly as designed. But `brain_identity` still reads `qwen36-27b` beside it, so the
record remains uninformative about which brain answered.

**Not fixed here** — no behavioural work was authorised in this pass. Logged as an open
defect with its cause identified.
