---
capability_id: myelinated-skills
title: Verify and reuse an offline Python procedure
status: experimental
gap_signals:
  - "check a reusable procedure against examples"
  - "combine previously verified Python procedures"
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

`workshop_skill` is optional. Each run gets a fresh offline Bubblewrap
guest with standard Python, one JSON input, read-only source and disposable
`/tmp`. It has no access to live code, memory, credentials or the persistent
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

## Inspection, invocation and composition

- `{"operation":"list"}` shows test counts, origins, contracts and offline
  run history. Optional `name` filters the list. `offset` accepts the next page.
- `{"operation":"invoke","name":"span","version":1,"input":[5,9]}` calls
  one version. Without `version` the newest verified version runs.
  Optional `expected` checks the answer. Otherwise success records only
  a completed JSON return. Reliability starts at 1/2 and counts each
  solo invocation once. Verification cases do not count as solo runs.
- A second procedure can declare `"dependencies":{"span":1}` and use
  `from skills.span import run as width`. Its own cases check the composition.
  Later revisions leave the original import pinned.
