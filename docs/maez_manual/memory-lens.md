---
capability_id: memory-lens
title: Evaluate memory associations on isolated snapshots
status: experimental
gap_signals:
  - "an earlier record was present but missed by a retrieval replay"
  - "uncertainty about whether a learned association still holds on later evidence"
prerequisites: []
external_prerequisites:
  - bubblewrap
acquisition: self-dev
covenant:
  consent-card-required: false
  exact-phrase-ratification: false
  covenant-touch: low
conflicts_with: []
reference_papers: []
implementation_files:
  - core/self_dev/memory_lens_tool.py
  - core/plastic/memory_experiment_reader.py
  - core/plastic/memory_lens_forge.py
  - core/plastic/memory_lens_evaluator.py
  - core/plastic/memory_lens_registry.py
  - scripts/memory_retrospective_miss_census.py
  - core/actions/action_engine.py
---

# Memory lens

`memory_lens` is an optional Tier 0 action for offline comparisons. A lens
nominates earlier records in a replay. A hit measures agreement with a later
link. It cannot establish historical use, truth or benefit. There is no
schedule, live recall influence or activation operation. Live influence
requires separate consent (Decisions 19–21 and ADRs 0045–0046).

## Inspection

`{"operation":"status"}` reports registry integrity, occupied shadow slots
0–15, their lens IDs and versions, and the number of dormant versions.
`{"operation":"list"}` pages versions and transition history. Optional
`lens_id` (alias `name`), `version` and current `state` match exactly. Each
term in `query` matches a case-insensitive part of the ID, tier or state.
`next_offset` is the next fragment offset with the same filters. Null ends
the list. A long history spans fragments of up to four transitions with
exact receipt hashes, slots and external provenance.

## Snapshots and evaluation

`snapshot_dir` names an existing isolated memory export or backup containing
`memory/` and `logs/`. Live directories, links and overlap with lens storage
are excluded. The optional `lifecycle_stage` is `gestation` (default), `lived`
or `rehearsal`. The examples assume an export already exists.

```json
{"operation":"census","snapshot_dir":"/exports/study"}
```

The read-only F1 census returns aggregate counts, evaluable outcomes, miss
rate, verdict, unavailable sources and delivery basis. Recorded delivery
takes precedence over lexical replay. Defaults are `min_evaluable=10` and
`k=6`.

```json
{"action":"memory_lens","params":{"operation":"evaluate_l1","snapshot_dir":"/exports/study","lens_id":"context","gap_id":"overlap","hypothesis":"Joint cues predict earlier notes","spec":{"limit":6}}}
```

IDs start with a lowercase ASCII letter and allow lowercase letters, digits,
underscores and hyphens up to 48 characters. A new ID starts at `version` 1
by default. Revisions have a distinct positive version and may cite an
earlier `parent_version`. The gap ID allows 128 characters and the hypothesis
allows 512. L1 fits contextual associations. Its optional
`spec` accepts `threshold`, `context_weight`, `recency` (each 0–100) and
`limit` (1–64).

`evaluate_l2` takes the same registration fields and Python `source` in
place of `spec`. The restricted program defines `rank(context, records, state)`
and optionally `fit(train_cases, config)` with a JSON `config` object. Each
training case pairs a `context` with its linked earlier `records`. Fitting
returns JSON state. Ranking receives these fields without the links.

- Context contains `cue`, `entity`, `skill_name` and `query_time_utc`.
- Each record contains `source_id`, `entity`, `skill_name`, `occurred_at_utc`,
  `acquired_at_utc` and `text` (null when withheld).

Ranking returns a list of up to 64 distinct supplied source IDs, possibly
empty. The read-only, network-isolated Bubblewrap guest excludes imports
and allows two seconds per exchange. Source is limited to 32,768 characters
and the request to 131,072 canonical JSON characters.

The host freezes the hypothesis, input and chronological split before
evaluation. Optional `evaluation_id` defaults to the execution root.
Defaults are `train_fraction=0.8`, `k=6`, `min_cases=100`, `seed=20260903`,
`min_relative_lift=0.05` and `max_p95_ms=25`. The receipt reports exact
gates, utility, latency, CPU checks and rank against 19 shuffled controls.
A passing verdict can still leave a lens dormant if all slots are occupied.
The host separates provenance classes and keeps fitted state private.
Returned data is untrusted. External provenance carries forward.

## Review and retirement

```json
{"operation":"audit","lens_id":"context","version":1,"snapshot_dir":"/exports/later"}
```

```json
{"operation":"demote","lens_id":"context","version":1,"reason":"Retiring this comparison"}
```

An audit replays frozen shadow state on a later independent window under
the original contract. Failed invariants, excessive rent or a measured loss
against the incumbent with sufficient cases retire the lens. Insufficient
evidence alone leaves the slot intact. Voluntary demotion requires an
explicit reason. Retirement frees the slot and appends a `DORMANT` scar
while preserving earlier receipts (Decision 35 and ADR 0040).
