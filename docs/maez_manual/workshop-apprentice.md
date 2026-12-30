---
capability_id: workshop-apprentice
title: Compose verified Workshop procedures from JSON examples
status: experimental
gap_signals:
  - "find a sequence of verified procedures that fits input and output pairs"
  - "compare a learned composer with its untrained starting point"
prerequisites:
  - myelinated-skills
external_prerequisites:
  - bubblewrap
  - torch
acquisition: self-dev
covenant:
  consent-card-required: false
  exact-phrase-ratification: false
  covenant-touch: low
conflicts_with: []
reference_papers: []
implementation_files:
  - core/self_dev/workshop_apprentice.py
  - core/self_dev/apprentice_net.py
  - core/self_dev/apprentice_search.py
  - core/self_dev/skill_guest.py
  - core/self_dev/myelinated_skills.py
---

# Workshop apprentice

`workshop_apprentice` is an optional Tier 0 action. Each apprentice is a small
CPU model that ranks sequences of existing `workshop_skill` versions. The
Workshop starts with no procedures or apprentices. There is no scheduled training, model
consultation, deployment or change to temperament. A match grants no authority
(Decisions 12, 14, 19–21, 27, 40–41 and ADR 0046).

## Inspection

`{"operation":"list"}` pages verified versions. Optional `name` matches exactly.
Each whitespace-separated term in `query` (up to 512 characters) matches a
case-insensitive substring of the name, purpose or pinned skill names.
Repeating the filters with `offset` set to `next_offset` reads the next page.
A null cursor ends the list. The record includes depth, parameter count,
checkpoint hash, held-out results, external provenance and solo reliability.

## Training and revision

This illustrative request assumes the named versions already exist in the
same provenance class. No such skills are supplied.

```json
{"action":"workshop_apprentice","params":{"operation":"train","name":"pairs","purpose":"Compose pair transformations","skills":{"swap":1,"increment_first":2},"sample_inputs":[[1,2],[3,4],[5,6],[7,8],[9,10],[11,12],[13,14],[15,16]]}}
```

Names start with a lowercase ASCII letter followed by lowercase letters,
digits or underscores, up to 48 characters in total. Python keywords are
excluded. A purpose takes 1–160 characters. The 2–16 verified pins and all
imports must agree on one version per name. Later revisions leave pins intact.

Exactly one input source is required. `sample_inputs` takes 8–64 finite JSON
values. Alternatively, `generator_source` (up to 32,768 characters) defines
`generate(rng)` for 64 calls in a separate guest. For example,
`def generate(rng): return [rng.randrange(40), rng.randrange(40)]` uses the
seeded random stream.

| Optional integer | Range | Default |
| --- | --- | --- |
| max_depth | 2–4 | 3 |
| train_episodes | 24–256 | 96 |
| heldout_tasks | 6–32 | 12 |
| epochs | 8–32 | 18 |
| seed | signed 64-bit | 0 |

Training uses successful multi-step traces and their contiguous subgoals.
The host reserves separate full-length programs and, where possible, distinct
input values. Small libraries can repeat a reserved program across tasks.
The trained and initial models receive the same held-out examples and a
budget of twice the trained depth per task. The report gives actual training
trajectory count, training milliseconds, `heldout_solved`, `heldout_total` and
`untrained_solved`. A shorter equivalent sequence can match. The counts
measure example agreement alone. Training can fail or yield no improvement.
An unsuccessful training attempt stays unversioned. A successful checkpoint
round trip appends a version and keeps earlier versions.

## Solving

```json
{"operation":"solve","name":"pairs","examples":[{"input":[2,9],"output":[10,2]},{"input":[3,7],"output":[8,3]}],"budget":32}
```

The optional `version` defaults to the latest verified one. A request takes
1–8 finite JSON pairs. Optional `max_depth` ranges from 1 to the trained
depth and defaults to that depth. The budget is 4–64 candidate steps, default
32. Each candidate costs one evaluation across all examples, including
discarded candidates in a batch. The host compares canonical JSON for every
pair. A match returns the ordered name and version pins. A clean miss returns
`ok: true`, `matched: false` and a null pipeline. It counts as an unsuccessful
solo attempt. Reliability is (solo matches + 1) / (solo attempts + 2).
Training and interrupted searches do not count. An invalid request, missing
witness or altered checkpoint fails the operation.

## Boundaries

Each read-only Bubblewrap batch has four seconds, 256 MiB and 64 KiB of
captured output. Batch JSON allows up to 128 nesting levels including framing.
A request allows 131,072 characters of canonical JSON. Each skill sees
only its own declared imports. Calls to the same skill in a batch can share
state. Results can vary on replay. Metadata and guest results are
untrusted. External provenance follows the input skills, turn and
scored runs contributing to reliability. The host
keeps receipts and checkpoints outside the guest and separates test and
ordinary-life history. Training and solving use at most four PyTorch
intra-operation threads, no CUDA tensors and no language model calls.
