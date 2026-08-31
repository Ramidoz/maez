# Phase 2B-B Formation — EPOCH 2 (OPEN)

Opened 2026-08-31 16:52:58 CDT, immediately after
**Lean evidence-integrity — LIVE CLOSED**.

Same nominator, same eligibility contract as Epoch 1. **No tuning was done on
Epoch 1's eight `nominated_none`.** The only thing that changed is the
conversational substrate underneath.

## Epoch record

| field | value |
|---|---|
| substrate commit (HEAD at open) | `3a967b7` |
| daemon start | 2026-08-31 16:52:58 CDT, pid 3537460 |
| formation gate start time | 2026-08-31 16:52:58 CDT |
| formation producer commit | `a1be6f8` (`core/learning/formation_runtime.py`), nominator `ddd2a32` (`core/learning/self_nomination.py`) |
| candidacy mechanism | `posthoc_extractive_self_nomination` |
| continuity-repair commit | `3d82840` (evidence preservation) + `487c7b4` (receipt identity) |
| live lean-repair witness | trace `7cc2c42805859cfa9f7ac981`, 2026-08-31 16:50:35, all ten checks pass |
| recovery | **nonexistent** |
| candidate count at open | **0** |
| `logs/interpretation_candidates.jsonl` rows at open | 8 — **all Epoch 1**, none counted toward Epoch 2 |

## Why the epochs are separate

Epoch 1 ran under a substrate where a lean-eligible turn could deliver 2 of 17
selected items with no receipt naming the omission. Epoch 2 runs under one where
that turn declines and delivers all 17. **The source distribution self-nomination
observes is materially different**, so their nomination rates must never be
pooled.

Epoch 1 stands, permanently, as:

> **8 formation passes; 0 candidates; epoch terminated because conversational
> evidence delivery was repaired for an unrelated defect.**

Nothing about Maez's ability to abstract follows from it. It was ended by the
builder, not by its own stop condition.

## Stop condition (unchanged from Epoch 1)

On the first `candidate_created`: **disable the formation gate, freeze the
complete turn plus nomination invocation / receipt / store / trace, grade the ten
checks, and only then read the candidate's content.**

Formation only. Recovery remains nonexistent and is not to be built.
