---
capability_id: myelinated-skills
title: Find, verify, stress-test and reuse offline Python procedures
status: experimental
gap_signals:
  - "check a reusable procedure against examples"
  - "combine previously verified Python procedures"
  - "check a property on generated inputs"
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
  - core/self_dev/myelinated_skills.py
  - core/self_dev/skill_guest.py
  - core/self_dev/workshop_runtime.py
---

# Myelinated skills

`workshop_skill` is optional. Each invocation, verification case or stress
stage gets a fresh offline Bubblewrap guest with standard Python,
read-only source and JSON data, and disposable `/tmp`. It has no access to live code, memory, credentials or the persistent
workshop. A passing test grants no permission to edit or deploy anything
(Decisions 12, 19–21, 40–41).

## Verification and revision

One possible call is

```json
{"action":"workshop_skill","params":{"operation":"verify","name":"span","purpose":"Width of a pair","contract":"two integers to one integer","limitations":"ordered endpoints only","source":"def run(pair): return pair[1]-pair[0]","cases":[{"input":[2,5],"expected":3}],"provenance_origin":"maez_solo"}}
```

The host compares each of 1–8 results with its expected JSON value.
Names use a lowercase letter followed by lowercase letters, digits or
underscores, up to 48 characters. A case has four seconds and at most
256 MiB. A procedure may import the standard library and pinned skills. A
procedure returns a value without printing. A failed attempt stays in
history. Passing all cases appends a version under that name. Examples
only establish what happened on those inputs.

Origin describes declared authorship. For `frontier_assisted`,
`frontier_receipt` identifies a consultation claimed by the proxy.
This link alone cannot prove which advice influenced the procedure.
Advice and guest output remain untrusted data. Neither speaks for Maez.

## Optional property checks

A stress test can check a property of a verified version on generated inputs.

```json
{"operation":"stress_test","name":"span","generator_source":"def generate(rng): return sorted([rng.randint(-20, 20), rng.randint(-20, 20)])","invariant_source":"def check(inp, out): return out >= 0 and inp[0] + out == inp[1]","count":50,"seed":42}
```

The optional `version` defaults to the latest verified revision. Its dependencies
stay pinned. The integer `count` is 1–128 (default 32). The signed 64-bit integer
`seed` defaults to 0. Each source accepts up to 32,768 characters within the
shared request limit. Three separate read-only guests run one batch each,
with four seconds, 256 MiB and 64 KiB of captured output per stage.
Returned batches allow up to 128 levels of JSON nesting including the batch framing.

- `generate(rng)` receives one seeded `random.Random` stream and returns
  a finite JSON input per call.
- The skill receives those inputs without either test source.
- The host pairs each original input with its observed output.
  `check(inp, out)` returns a boolean in a separate guest.

The first failing case includes its zero-based index, input and observed
output when available. Large values have marked previews and hashes.
An exception in a case counts as a failure. A missing or invalid batch
fails the operation and leaves unscored cases marked skipped. Repeating
the same generator, count and seed reproduces the input sequence when
the generator uses only the supplied stream for randomness. Code can
share state within a stage. Other sources of variation can affect replay.
A pass records agreement with the supplied check on this batch only.

## Inspection, invocation and composition

- `{"operation":"list"}` shows test counts, origins, contracts and offline
  run history. Optional `name` filters exactly. With `{"operation":"list","query":"width pair"}`,
  every space-separated search term matches a case-insensitive substring
  of the name, purpose, contract or limitations. The query accepts up to
  512 characters. The same filters and `offset` set to `next_offset` return
  the next page. Each version has cumulative `stress_passed` and
  `stress_failed` case counts and a `last_stress_seed`.
- `{"operation":"invoke","name":"span","version":1,"input":[5,9]}` calls
  one version. Without `version` the newest verified version runs.
  Optional `expected` checks the answer. Otherwise success records only
  a completed JSON return. Reliability starts at 1/2 and counts each
  solo invocation once. Verification and stress cases do not count as solo runs.
- A second procedure can declare `"dependencies":{"span":1}` and use
  `from skills.span import run as width`. Its own cases check the composition.
  Later revisions leave the original import pinned.
