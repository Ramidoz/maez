# `interpretation_candidates` slot — prior-art archaeology

Read-only. No wiring, no daemon change, no candidate created, no
persistence touched. `833efa1` remains frozen and unwired. **This pass
does not recommend adoption; discovery and suitability are separate
rulings.**

Target: the pre-existing slot in
`core/cognition/moment_assembly_diagnostic.py` (`:392`, `:2184`, `:2212`).

Method: structural instruments only. Grep for discovery; AST call/import
graphs and runtime log records for proof. Every claim below names its
instrument.

## Classification

> ## C — DORMANT / PLACEHOLDER ANATOMY

The slot exists in the schema map, the constructor and the validator, and
its containing record is genuinely live across four production surfaces.
No live causal path populates it.

**B is ruled out** — it observes nothing. **D is ruled out** — the
mechanism is a reserved null placeholder, not a differently-named live
mechanism. **A is refuted** by 16,496 runtime records.

## The eight answers

**Q1 — What is it: PROVEN** (code + AST + git). A single organ-slot
envelope `{schema_version, state, value, source_ids}`, not a list.
`_default_slot()` yields `state="not_implemented", value=None,
source_ids=[]`.

Decisively, `validate_slot` (`:487-491`) **structurally forbids it from
holding content**: `not_implemented` *requires* `value is None` and empty
`source_ids`. And it has **no value schema at all** — I verified 8
sibling `_validate_*_value` branches exist (anticipation, open_loops,
body_state x2, counterevidence, surprise_delta, topology x2) and none
covers this slot. Every sibling organ also has a slice doc in
`docs/slices/organs/`; this one has none.

**Q2 — Who produces it: PROVEN NOBODY** (AST). 27 call sites of
`build_diagnostic_record` / `build_bypassed_record`; **zero pass
`interpretation_candidates=`**. Only `moment_assembly_turn` is imported
by production (daemon, telegram x2, web, cli), and it writes bypass
records without the kwarg.

**Runtime proof, verified independently by me** against the live 110 MB
`logs/moment_assembly_diagnostic.jsonl`:

    records carrying the slot     16,496
    states                        {'not_implemented': 16496}
    non-null value                0
    any source_ids                0

**Q3 — Who authors content: PROVEN NOBODY.** No builder exists — zero
functions in the module match `interp`. Not LLM, not substrate, not
heuristic.

**Q4 — What evidence feeds it: PROVEN NONE.** `source_ids` is the
family's only provenance channel and is forced empty by the validator.

**Q5 — What decides "this is an interpretation": PROVEN — NOTHING
DOES.** No classifier, pattern rule, prompt, threshold, value schema or
self-nomination mechanism. The module's only classifiers
(`classify_projection_tension`, `classify_missed_interval_cause`) are
mechanical closed-enum classifiers for unrelated organs.

**Q6 — Where does it go: written somewhere, read by nothing** (AST +
runtime). Records append to a JSONL — no SQLite, no ledger — and every
record carries `audit_boundary="not_audit_evidence"`. The module's own
readers have zero production callers, and the counterevidence reader
actively raises `ImportError("counterevidence reader is
diagnostic-only")`. Nothing reaches a prompt, planner, ranker or recall.

**Q7 — Does it move standing: PROVEN ABSENCE**, three independent ways.
The module's import closure reaches no soul, memory-promotion, M1,
reflection, dream, self-model, trust or confidence module. It has no
production reader. And with zero kwarg passes the expression
`interpretation_candidates or _default_slot()` can only ever yield the
constant.

**Q8 — Why was it built: PROVEN (b), a diagnostic aperture deliberately
reserved.** Introduced by `e77d7de` (2026-05-08), whose message says:
*"…bypass records, and **reserved anticipation / interpretation
slots**. Production paths are AST-blocked from importing or writing the
diagnostic."* The governing rules doc defines the state plainly:
**"`not_implemented` means the organ does not exist yet."** No rename,
no predecessor, never touched since.

## What this means for Phase 2B — findings, not a recommendation

**The body did not already have this organ.** The name was a reserved
hole with a label. Phase 2B-A is not reinventing anything.

**The hardest question remains entirely unanswered.** Nothing anywhere
decides that some cognition counts as a derived interpretation. Whoever
chooses harvesting versus a dedicated reflective moment is deciding it
for the first time.

**And the organ family it sits in is architecturally anti-interpretive.**
`COUNTEREVIDENCE_FORBIDDEN_FIELDS` rejects `trust_score`, `truth_score`,
`confidence`, `adjudicated`, `resolved`, `winner`, `severity`;
`FORBIDDEN_ANTICIPATION_VALUE_KEYS` rejects the confidence family. The
rules doc states *"severity is interpretation, the organ observes"*.

That last point is worth carrying forward on its own merits: **an
existing organ family in this substrate already enforces the
observation/adjudication split by refusing adjudication vocabulary at
the schema boundary** — the same instinct behind removing `granted_by`
from the epistemic axis, arrived at independently in May.

## Method note

Two claims in this pass would have been wrong under substring
instruments, and both were caught by structure: the slot *appears*
implemented because it is registered in the schema map and validated on
every record, and it *appears* to be a live interpretation channel
because 16,496 production records contain it. Presence in a schema and
presence in a log are not presence of a mechanism.
