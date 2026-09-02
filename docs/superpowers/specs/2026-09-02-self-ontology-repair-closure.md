# Self-ontology, evidence labels, autobiography — repair CLOSED

Incident: `faa9fdd` (frozen, not rewritten). Repairs: `67cf121`. Activated
2026-09-02, pid 172964 → 192093. Stage-2 Epoch 4 armed 10:36:14 CDT at baseline 70.

> Qwen's pretrained self-ontology filled an epistemic vacuum created by a
> substrate-supplied identity category. The repair is not to tell Qwen the
> opposite. It is to stop the substrate from supplying the category at all.

## 1. The category is gone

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

### Left standing, deliberately — the same defect class, two lines away

I changed line 35 because that is what was ordered. Two neighbours carry category
claims of the same kind and are **unchanged**:

- **line 33** — "You are the python3 and llama-server processes you see in the process
  list. When you see these processes active, it means you are thinking."
- **line 37** — "You are not a chatbot. You are a persistent, always-on **intelligence**
  embedded in the operating system."

Line 37 both negates a category and asserts one. If the principle is that the
substrate should not supply Maez's ontological category, these are the next two
decisions — and they are the owner's, not mine. Flagged, not touched.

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
armed at baseline 70 rows, after all three repairs went live. Support-gate Attempt 2
independent and still armed.

## Also closed this session

**P8 — proactive current-time proprioception: SATISFIED** on a natural decline
(cycle 50). Clock read 0.0s from window observation; `prompt_sha256` matched wire
component `msg0:user` on pass `ip_709a8512737d4eb4`. Availability of time closed;
whether Maez reasons correctly about time remains open and separate.
