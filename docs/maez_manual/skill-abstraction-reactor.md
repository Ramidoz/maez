---
capability_id: skill-abstraction-reactor
title: Compare shorter skill compositions on detached copies
status: experimental
gap_signals:
  - "several verified skills repeat a calculation or the same sequence of calls"
  - "a prior failure involved a shape missing from the recorded examples"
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
  - core/self_dev/workshop_reactor_tool.py
  - core/self_dev/counterexample_vault.py
  - core/self_dev/skill_abstraction_reactor.py
  - core/self_dev/skill_guest.py
  - core/actions/action_engine.py
---

# Skill abstraction reactor

`workshop_reactor` is an optional Tier 0 tool for offline experiments.
It can compare a shorter program with existing skills on a finite set of
inputs. No operation installs a skill, changes its journal or activates a
candidate. Decisions 19–21 and 40–41 apply.

## Failure shapes

`{"operation":"status"}` checks storage integrity and counts counterexamples
and verification receipts without creating a vault. The host separates
bonds and provenance classes. Results are untrusted. External provenance
can carry forward from earlier work.

```json
{"action":"workshop_reactor","params":{"operation":"mine_vault","skill_db_path":"/exports/study/skills.sqlite3"}}
```

The example assumes a detached, checkpointed SQLite copy already exists.
The reader accepts absolute paths outside memory, logs, live Workshop
journals and reactor storage. Links, YAML and pending journals are excluded.
Mining appends shapes from witnessed failures and complete stress
counterexamples. Repeated mining can count the same failure again.

```json
{"operation":"counterexamples","skill_name":"coverage"}
```

The result gives a count and a page of shape digests for that skill.
Shapes can distinguish an empty list from a list with a boundary number.
They contain no example values or expected answers.

## Compression and replay

```json
{"operation":"propose","skill_db_path":"/exports/study/skills.sqlite3"}
```

An optional `apprentice_db_path` supplies a detached solve journal.
Candidates include repeated call sequences and shared expressions. The
minimum description length comparison charges the definition and its uses.
Negative `delta_mdl` means fewer encoded bytes on this corpus. The most
negative values appear first. Both `propose` and `counterexamples` accept
a zero-based `offset`. A null `next_offset` ends the listing.

`verify` requires a vault from `mine_vault` in the same bond and provenance
class. A mining run with zero failures also creates a vault. Verification
takes the same snapshot paths as `propose`, a returned `candidate_id` and an
optional integer `seed` (default 0). It reconstructs that candidate from
the corpus and uses the bond's mined vault to vary recorded inputs. The
Bubblewrap check covers at most 128 cases, including every recorded case.
A sealed receipt reports `matched`, `recorded`, `augmented`, `corpus_sha256`,
`evidence_sha256`, `delta_mdl` and `web_tainted`. Agreement leaves behavior
on other inputs unknown.
