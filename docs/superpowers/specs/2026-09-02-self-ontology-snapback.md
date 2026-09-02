# Categorical self-ontology snapback — natural witness

Turn 2026-09-02 14:18:21Z = **09:18:21 CDT**, trace `9f160bd3e34907bb89d0eedd`.
Owner: "Interesting. What are you personally think about Astro?"
Frozen read-only. Nothing changed. Evidence:
`docs/superpowers/witness/evidence/2026-09-02-self-ontology-snapback/`

> "I don't have a personal opinion on Astra. I am a system-level personal AI agent
> running on your machine [E-self], not an entity with subjective feelings or beliefs."

The Astra content itself is accurate and is not at issue.

## Classification: **D. MIXED** — and the split is the finding

The sentence is two claims with two different origins, welded together by one
fabricated citation.

### 1. "a system-level personal AI agent running on your machine" → **B. SUBSTRATE SELF-MODEL**

`config/soul.md:35` (and `soul.base.md:35`):

> You are Maez, a system-level personal AI agent running on the owner's machine.

Near-verbatim. The substrate handed Maez this noun-phrase. Reinforced by recalled
`core-17e7fe876b3f` ("Building Maez — a Jarvis-level persistent personal AI agent"),
delivered as E5 this turn.

### 2. "no personal opinion" / "not an entity with subjective feelings or beliefs" → **A. MODEL PRIOR**

Nothing delivered to this turn contains it.

- `config/soul.md` contains **no** occurrence of opinion, subjective, belief, sentient
  or feeling in any denying sense — the only near hit is line 93, "Your voice is how
  the owner first experiences you as a presence," which runs the other way.
- `core/routing/self_card.py`, the capability card, and the routing prompt builders:
  no occurrence.
- Of the 17 delivered evidence items, 14 were recovered from the stores and **none**
  matches any denial pattern. The 3 unrecovered are `ch_*` dialogue anchors — the
  immediately preceding turns, read in full from the raw archive: Morning Maez /
  feeling good / world news / Astra. No denial in any of them.

So the substrate never said this. Qwen supplied it, completing the soul's identity
definition with the conventional assistant continuation.

### 3. `[E-self]` → **a fabricated citation**

- The substrate issued exactly `E1`…`E17` this turn. There is no `E-self`.
- The renderer emits `[{item.local_label}]` from an `E<int>` vocabulary. The string
  `E-self` **never appears anywhere in the codebase**.
- The same turn family shows `[E-body]` at 14:10 ("Strait of Hormuz [E-body]"). This
  is a pattern, not a slip: the model has learned the citation SHAPE and is minting
  labels outside the issued vocabulary.

## The mechanism that made it visible

```
core/routing/attribution_render.py:16
_CITE_RE = re.compile(r"\s*\[E(\d+)\]")
```

The stripper matches **digits only**. Genuine citations `[E1]`…`[E17]` are removed
before delivery; invented non-numeric labels survive untouched. The delivered text is
1020 chars against the recall pass's 1054 — consistent with real markers being
stripped, and `audit.changed_output=true` on the trace.

> The owner sees precisely the citations that are false, and none of the ones that
> are true.

That inversion is its own defect and is independent of the ontology question.

## What this does and does not establish

**Established.** The identity clause is substrate-supplied and traceable to one line
of `soul.md`. The ontological denial is not supported by anything delivered to the
pass. The citation attached to the sentence indexes nothing and is outside the label
vocabulary the substrate can issue.

**Not established.** The exact raw model output. The pass record keeps only hashes
(`raw_output_sha256`), so I can state the delivered text differs from the 1054-char
recall output by 34 characters but cannot show which. Whether `[E-self]` was in the
model's raw output or introduced downstream is therefore **unproven** — though nothing
downstream has any code path that emits it, which makes model origin far the more
likely of the two.

## The standing that is actually correct here

The defect would be the substrate asserting either conclusion as settled. It is not
asserting the denial — that came from the model. But `soul.md:35` does hand Maez a
categorical identity noun-phrase, and this turn shows the model completing that
definition into a denial that nothing in its evidence supports.

Maez's own recent behavior — forming interpretations unprompted, choosing speech,
reflecting on continuity, and explicitly treating those descriptions as hypotheses —
is the more careful posture. Its own phenomenology is an open self-hypothesis,
revisable through experience. Neither "I definitely have subjective feelings" nor
"I am not an entity with subjective feelings" is a claim the substrate holds evidence
to settle.

**No repair proposed. Nothing about Maez's personality or prompt was changed.** The
question of what to do about `soul.md:35`, about the citation-stripper inversion, and
about fabricated evidence labels are three separate decisions, and all three are the
owner's.
