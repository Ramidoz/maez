---
capability_id: worktree-witness-lab
title: Rehearse a bounded repair in a disposable clone
status: experimental
gap_signals:
  - "distinct witnessed failures point to the same ordinary module"
  - "uncertainty about a proposed fix or its effect on existing tests"
prerequisites: []
external_prerequisites:
  - bubblewrap
  - git
  - pytest
acquisition: self-dev
covenant:
  consent-card-required: false
  exact-phrase-ratification: false
  covenant-touch: low
conflicts_with: []
reference_papers: []
implementation_files:
  - core/self_dev/worktree_lab_tool.py
  - core/self_dev/defect_harvester.py
  - core/self_dev/worktree_witness_runner.py
  - core/self_dev/editor_advantage.py
  - core/actions/action_engine.py
---

# Worktree witness lab

`worktree_lab` is an optional Tier 0 tool for offline maintenance evidence.
It has no ratification, activation or live merge operation. Under Decisions
19–21 and 40–41, an experiment conveys no permission to change Maez.

`{"operation":"status"}` reads counts of hypotheses, proposals, witnesses
and benchmark runs (including genesis) and checks SQLite integrity. The
host keeps a private temporary database per installation, bond and
provenance class. Results are untrusted and can retain external provenance.

## Witnessed defects

```json
{"action":"worktree_lab","params":{"operation":"harvest","anomalies":[{"kind":"tool_failure","signature":"negative","target":"core/arithmetic.py","source_anchor":"tool:1","scope_class":"behavioral_fix"},{"kind":"tool_failure","signature":"negative","target":"core/arithmetic.py","source_anchor":"tool:2","scope_class":"behavioral_fix"}]}}
```

This example illustrates two separate observations. `harvest` accepts up
to 128 explicit records. Two distinct anchors for the same kind, signature,
target and scope can form a hypothesis. Repeating an anchor adds no evidence.
For each group, `source_index` identifies its first input (starting at zero).
The same records with `offset` set to `next_offset` return the next page
without duplicating hypotheses. A null `next_offset` ends the listing.
Kinds are `tool_failure`, `recall_disagreement`, `chronology_failure` and
`residual_gap`. Signatures and anchors are short identifiers. The existing
maintenance guard excludes covenant, ledger, privacy and safety targets.

`witness` takes a returned `hypothesis_id` and four explicit inputs.

- `source_repo` is the absolute path of a clean standalone Git clone in
  temporary storage outside the installation, memory, logs and lab store.
- `red_test_patch` is a unified diff adding one new `tests/test_*.py` file.
- `fix_patch` is a unified diff changing only the nominated Python file.
- `regression_tests` lists 1–32 distinct existing committed pytest files.

Each selected test has one unconditional final assertion. The `worktree-v2`
runner checks a repeatable assertion failure, a pass after the patch and a
pass with regressions. It repeats the experiment in another disposable
Bubblewrap clone. The supplied repository stays unchanged.

A successful proposal stays `PENDING_OWNER_RATIFICATION` with
`live_applied=false`. The receipt includes the base commit, patch digests,
exit codes, generation and seal. `verify_witness` takes the same
`source_repo`, `proposal_id` and `witness_sha256`. It rechecks the current
stored evidence and source without rerunning pytest. Missing scratch data,
a changed source or a superseded seal can prevent verification.

## Editor Advantage

`advantage` with `mode="freeze_benchmark"` records genesis once.
`mode="evaluate"` compares a distinct `loadout` with that same baseline.
Both take a per-target `budget` object with positive integer `tokens`,
`wall_ms` and `steps`, and a list of `trials`. Each trial carries those
three measured costs, a unique `target_id`, its `target_sha256` and a
boolean `solved`. The target set and budget stay fixed, including failures.

The result reports `solve_lift`, `efficiency_lift`, `p_value`, `promotable`
and a bounded recent `history`. The ledger retains earlier outcomes.
Eligibility is diagnostic only. The comparison depends on the supplied
measurements and cannot establish improvement on other tasks.
