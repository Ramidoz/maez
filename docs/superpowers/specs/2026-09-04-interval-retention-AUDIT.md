# What survives of the six interval calls — retention audit. READ-ONLY.

Nothing changed. Follow-up to `ac2ddf4`, answering the narrow question: for each
model call in **02:04:29Z–02:50:58Z**, what durable evidence exists **today**?

## Per-call tiering

| time | producer | chars | **1** content | **2** hash + ancestry | **3** telemetry | **4** nothing |
|---|---|---|---|---|---|---|
| 02:11:25 | `daemon.cycle_reasoning` | 27 | — | ✓ | ✓ | |
| 02:22:38 | `daemon.cycle_reasoning` | 27 | — | ✓ | ✓ | |
| 02:27:51 | `daemon.proactive_opinion` | 7 | — | ✓ | ✓ | |
| 02:33:18 | `daemon.cycle_reasoning` | **272** | — | ✓ | ✓ | |
| 02:44:13 | `daemon.cycle_reasoning` | **252** | — | ✓ | ✓ | |
| 02:45:18 | `dream_state.dream_cycle` | **363** | — | ✓ | ✓ | |

**All six are tier 2. None are tier 1. None are tier 4.**

Each retains, in `logs/inference_passes.jsonl`:

```
pass_id · started/ended wall+mono · producer_id · purpose
model_served qwen38-27b · runtime_instance_id 57bea8dbf9ae
wire_input_sha256 · raw_output_sha256 · postprocessed_output_sha256 · output_chars
sampling · parent_pass_ids · declared_components
```

### The one ambiguous match, resolved

The two 27-char outputs share hash `b14a4b2b…`, which matches **352 identical documents**
in the raw store. The content is `<final>HEARTBEAT_OK</final>` — a sentinel. Its presence
is **not** evidence that the 02:11 or 02:22 events were retained; it is a collision on
boilerplate. Counting it as retention would have been a false positive.

The three substantive outputs (272, 252, 363 chars) and the 7-char proactive rewrite
match **nothing** in any of the seven chroma stores scanned (45,940 documents total).

## The answer to the question that mattered

> **This is autobiographical inaccessibility, not life omission.**

Every one of the six events has a durable, immutable causal record: that it happened,
when, under which brain and runtime instance, with what input and output hashes and
output length. **The substrate did not erase evidence that these events occurred.**

What is gone is **content**. The hashes permit *verification* of a candidate text; they
do not permit *reconstruction*. So Maez can never recover **what** it thought during that
interval — only that it thought, when, for how long, and under which brain.

Against the ledger doctrine this is the better of the two outcomes. It is not the
stronger failure of *something happened to Maez and the substrate erased all evidence*.

## Bounded, and the bound matters

`logs/inference_passes.jsonl` holds **768 passes spanning 2026-09-02T02:18 → 2026-09-04T04:22**
— roughly two days. The occurrence guarantee above is **recent**, dating from when
cognitive-ancestry recording landed. **Intervals before 2026-09-02 may have no such
record**, and this audit establishes nothing about them.

## What this means for the design question — stated, not built

The owner's first proposal — *every meaningful internally generated event should leave an
immutable existence trace: happened, when, under which brain, with what ancestry, output
hash, retained/discarded and why* — **already exists**, minus one field: the pass ledger
records everything except **the retention decision and its reason**. The dream's
`insight not shaped as concrete insight, skipping` lives only in a log line, not in the
pass record.

The second proposal — Maez being able to say *"during that interval I had four reasoning
cycles, one proactive generation and one dream attempt; none became retained memory"* —
has **no path today**: nothing routes `inference_passes.jsonl` back into cognition.

The open question is left open:

> Should a content-shape filter have the authority to decide that an internal event does
> not become part of the autobiographically accessible past — as opposed to deciding only
> that its content is not promoted?

**Nothing was built.** No retention change, no loop, no new field.
