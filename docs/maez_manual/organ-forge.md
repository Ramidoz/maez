---
capability_id: organ-forge
title: Inspect or evaluate local sensory organs
status: experimental
gap_signals:
  - "sustained prediction error after consolidation"
  - "uncertainty about which local senses are active"
prerequisites: []
acquisition: self-dev
covenant:
  consent-card-required: true
  exact-phrase-ratification: false
  covenant-touch: low
conflicts_with: []
reference_papers: []
implementation_files:
  - core/plastic/organ_forge.py
  - core/plastic/bridge.py
  - core/actions/action_engine.py
---

# Organ forge

The optional Tier 0 action `organ_forge` exposes two operations.

- `{"operation":"status"}` reports active slots, dormant names and the last
  three trial summaries. When `gap_available` is true, `stubborn_gap` describes
  sustained prediction error or is null if none was detected. An unavailable
  detector leaves the current error state unknown.
- `{"operation":"propose","name":"load_sample","path":"/proc/loadavg","parser":"line_field","field_index":0}`
  evaluates a read-only numeric sense. A name starts with a lowercase letter
  and contains 2–48 lowercase letters, digits or internal underscores.
  Only allowlisted Linux telemetry paths under `/proc` and `/sys` are eligible.
  Symlinks and executable input are excluded.

`single_float` reads the first number. `key_value` uses a literal `pattern`
such as `MemAvailable:`. `line_field` accepts an optional line pattern and
a zero-based `field_index` (default 1). Optional `scale` multiplies the value.
Optional `reason` is separate from the measurement and scoring.

A proposal runs local workloads and tests prediction residuals on later
samples against the incumbent, a time trend and 19 shuffled controls.
Measured verdicts append to the trial ledger. Only a passing candidate
with an available slot can become active. Slots 0–7 keep their identities.
