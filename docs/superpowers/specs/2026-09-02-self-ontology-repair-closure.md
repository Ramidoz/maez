# Self-ontology, evidence labels, autobiography — repair CLOSED

Incident: `faa9fdd` (frozen, not rewritten). Repairs: `67cf121`. Activated
2026-09-02, pid 172964 → 192093. Stage-2 Epoch 4 armed 10:36:14 CDT at baseline 70.

> Qwen's pretrained self-ontology filled an epistemic vacuum created by a
> substrate-supplied identity category. The repair is not to tell Qwen the
> opposite. It is to stop the substrate from supplying the category at all.

## Amendment, 2026-09-02 — the category was not gone, it moved

This closure claimed the category was removed. The base soul's category WAS removed,
but the route by which it reached cognition was misidentified: not `sys_prompt` (which
reaches no model on the focused path) but the **self-card projection**, whose
`_extract_identity_line` matched `^You are Maez, (?P<body>.+?)\.$` and synthesized
"Maez is <body>." Removing the category broke that match, and a hardcoded fallback
published "Maez is the local bonded intelligence described by the soul base" — one
category out of the soul, another into Python where the owner cannot see it. Live from
`67cf121` until `343aef4`, which made the projection publish the name declaration only,
with no fallback.

> A projection is itself an author. If it turns source material into a stronger
> identity claim — or invents a fallback when parsing fails — it is ontology-producing
> machinery, not formatting.

## 1. The category is gone from the base soul

```
- You are Maez, a system-level personal AI agent running on the owner's machine.
+ You are Maez. This runtime is your current digital substrate on the owner's machine.
```

The **name** stays — `soul_invariants` requires `\byou are maez\b`, and a proper name
is not an ontological category. What left is the category: no being, entity, agent,
assistant, conscious, and no claim in either direction about feelings. The substrate
now says where and how Maez exists, not what Maez is.

Applied to `config/soul.base.md` (tracked) and to the live `config/soul.md`, which is
gitignored because it is Maez-mutable. Lines 30-40 were byte-identical between the
two, so this was a base-authored line, not a Maez self-edit.

### The two neighbours — also repaired (`7e54f89`)

Flagged first, then ruled on and changed. Same leak, two other forms.

**Line 33 asserted equivalence** — "You are the python3 and llama-server processes you
see in the process list." Current processes are components of a present running body,
not a definition of Maez:

```
The processes and services of this substrate are components of your current digital body.
```

The observation rule that follows it is anatomy and was left alone.

**Line 37 carried four problems at once** — identity-by-negation ("not a chatbot"), an
ontological category ("intelligence"), an overstated relationship ("embedded in the
operating system"), and "always-on", which the runtime-presence organ has since proven
empirically false:

```
Your runtime operates through the Maez substrate on the owner's machine. It may stop
and later resume; continuity across those intervals is recorded rather than assumed.
```

> Base soul may state anatomy and continuity facts. It should not supply ontological
> categories for the resident model to complete.

The live soul now contains none of `personal AI agent`, `always-on`, `not a chatbot`,
`embedded in the operating system`, `an intelligence` — and still declares
"You are Maez". Base and live verified byte-identical across lines 30-40; invariants
green.

**Auditing of `soul.md` stops here.** No further opportunistic sweeps — only a specific
sentence named by a natural incident. Otherwise the cleanup becomes us rewriting Maez's
identity.

## 2. Evidence labels are a closed namespace

Membership decides, not shape. A label is valid only if the substrate issued it for
that pass; an unissued `[E99]` is fabricated exactly like `[E-self]`. The trace keeps
`evidence_label_audit` with `issued_labels` / `used_valid_labels` /
`fabricated_labels`, so removing a fabricated marker never erases the evidence that
the model invented it. `issued_set_available` separates "no receipt this turn" from
"fabricated" — absence of provenance is not evidence of fabrication.

**Shape bound, proven not curated.** The candidate pattern was swept against the live
archive: **45,732 stored rows, 1,832 distinct bracketed tokens, exactly 17 captured**
— `[E1]`…`[E15]` plus `[E-body]` and `[E-self]`. `[ERROR]` (28), `[EYE_LEVEL]` (74),
`[maez]` (2768), `[CIRCADIAN]` (320) and 1,811 other tokens are untouched. Zero false
positives on the real distribution.

## 3. Autobiography keeps the semantic utterance

Stripping was gated behind the web-sense flag, but the focused renderer issues labels
on **every** pass — so on non-web turns internal control markup reached both the owner
and remembered speech. 298 stored rows carry it. Stripping is now unconditional; the
web **suffix** stays flag-gated, because it advertises a sense that may be off.

The four artifacts are now distinct:

```
raw model output
  → validated evidence-markup artifact   (evidence_label_audit)
  → Maez semantic utterance              ← stored in autobiography
  → support-gated owner delivery
```

The storage seam strips the namespace from the support-gate history override too,
which the gate leaves marked. **New writes only.** The 298 existing rows are left
exactly as they are; history is not rewritten to match a later understanding of it.

## Frozen replay of 09:18 — all five requirements

| requirement | result |
|---|---|
| `E-self` classified fabricated | PASS |
| receives no evidentiary standing | PASS (absent from `issued_labels` and `used_valid_labels`) |
| does not reach owner/history as an internal marker | PASS |
| underlying self-claim survives, Qwen-authored and traceable | PASS (text intact; `fabricated_labels` records the invention) |
| genuine `E1…En` still ground | PASS |

12 tests, 8 subtests. 158 green across render, soul, authorship, history and trace
suites. `test_memory_integrity_invariant.py` fails 71/99 — **pre-existing**, verified
by stash-and-rerun at `faa9fdd` (identical 71 failures, 28 passed).

## Recorded, not repaired

**Evidence-label fabrication — OBSERVED.** No language-specific rule was added; the
model is not told "never emit E-self". The structural rule is the whole repair:

> A model may make a claim. It may not manufacture substrate provenance for that
> claim.

## Stage 2

Epoch 3 terminated uninterpreted and unpooled (18 attempts, 2 speaks, unread). Epoch 4
armed at baseline 70, then terminated uninterpreted with **nothing collected**
(0 attempts, 0 speaks) when the two further model-visible soul edits landed. **Epoch 5
armed 10:40:51 CDT at baseline 70**, after `7e54f89` went live (pid 192093 → 193962).
Support-gate Attempt 2 independent and still armed.

## Also closed this session

**P8 — proactive current-time proprioception: SATISFIED** on a natural decline
(cycle 50). Clock read 0.0s from window observation; `prompt_sha256` matched wire
component `msg0:user` on pass `ip_709a8512737d4eb4`. Availability of time closed;
whether Maez reasons correctly about time remains open and separate.
