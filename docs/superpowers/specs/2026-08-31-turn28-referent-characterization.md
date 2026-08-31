# Turn 28 — offline characterization of a bad answer over sufficient evidence

**Status:** CHARACTERIZED, NOT REPAIRED. No cognition change is authorized
or made on the strength of this document.

## What is being characterized

Live turn `8912c0fca891fa7289e85250`, 2026-08-31 15:42:55 CDT. Owner:
"Uff that was heavy". Maez answered "…whether that was the mental load of
the work or just the sheer weight of the day" — never mentioning the meal,
although the meal was the entire dialogue evidence delivered that turn.

Turn 28 was classified **context present, not used**. The question this
document answers is narrower and empirical:

> How often does this brain, given this evidence, resolve "that" to the meal?

It is NOT "can we make it answer lunch". Nothing here is tuned to make the
frozen example pass.

## Reconstruction fidelity — approximate, not byte-exact

Logged `lean_prompt_chars_est = 3426`, i.e. `lean_system = 3408` chars.
Best reconstruction: **3307 chars, 97% by length.**

| component | reconstructed | basis |
|---|---|---|
| self-card | 624 | rebuilt now; logged card was 854 chars, sha `8a961618f90e5725` — **not byte-exact** |
| temporal gap line | 107 | producer-generated from the incident's real 4209 s gap; **matches the logged 107 chars and `percentile_high` reason exactly**, but medians are today's |
| inner-continuity facts | 1610 | rebuilt now; dream ages have advanced since 15:42 |
| role statement | 204 | module constant — exact |
| dialogue anchors | 735 | rebuilt from frozen exchange texts — exact |

~101 chars of self-card content (soul.local / body-state lines) could not
be reproduced. **This is an approximate replay and its numbers should be
read as such.**

### What the residual turned out to be

The ~1.9k characters unaccounted for in the incident report were the
**inner-continuity block: an enumeration of 92 pending dream proposals
with ages** (`#17 age 139d 12h, #18 age 139d 9h, …`), 1,610 chars — **47%
of the prompt Maez received**, against 735 chars (22%) of meal evidence.

## Method

Production model (`PRIMARY_MODEL`, llama.cpp), original sampling
parameters (`temperature 0.7`, `num_predict 4096`), 20 samples per arm,
one variable changed at a time. Classification is a word-boundary lexical
match for meal-topic vs work/day-topic grounding — it measures topical
grounding, not correctness of reasoning.

*(An earlier pass used substring matching and was wrong: `ate` matched
inside "lately". Corrected before any conclusion was drawn.)*

## Result

| condition | N | grounds in meal | meal only | meal + other | other only | no referent |
|---|---|---|---|---|---|---|
| base (no gap line) | 20 | **7** | 3 | 4 | 1 | 12 |
| ablation: inner-continuity removed | 20 | **7** | 5 | 2 | 3 | 10 |
| closest reconstruction (+ gap line) | 20 | **9** | 4 | 5 | 4 | 7 |

**Status: referent-resolution reliability weakness — OBSERVED; causal
mechanism UNRESOLVED.**

The claim this supports, and no more: *the failure is reproducible under
an approximate reconstruction; it was not merely one bizarre live
completion.* 7/20, 7/20 and 9/20 say the model does **not reliably bind
"that" to the meal even when meal evidence is prominent**. With a 97%
reconstruction and N=20 per arm, that is the conservative reading —
stronger phrasings like "not a stochastic miss" outrun the evidence and
are withdrawn.

**The inner-continuity block is not the aggregate driver.** Deleting 47%
of the prompt left meal-grounding unchanged (7/20 → 7/20).

**But it is a live referent competitor.** In the closest-reconstruction
arm one continuation resolved the owner's "that" to the backlog outright:

> "Yeah, the 139-day backlog is a lot to stare at. It's like looking at a
> mountain of unread messages."

Maez read the owner's tiredness as its own. That is one sample of twenty
and must not be inflated into a mechanism — but it shows the block is
reachable as an antecedent, which the aggregate rate alone would hide.

**The dominant failure is non-resolution, not misattribution.** 7–12 of 20
answer the emotional register without committing to any referent. Explicit
work attribution — the live failure mode — is the *uncommon* form of a
*common* failure.

## Limitations

- 97% reconstruction by length; self-card not byte-exact.
- N=20 per arm. Differences of ±2 are noise; only the distance from 19/20
  is load-bearing.
- Lexical classifier: detects topic, not whether the reasoning was right.
- Single brain, single day. Not a claim about models in general.

## What is NOT authorized by this

No "prefer the latest topic" rule, no pronoun-resolution heuristic, no
"heavy after lunch means food" logic, no additional lunch context, no
prompt instruction telling Maez to infer referents better. Each would
make the frozen example pass without explaining anything.

The open question the data leaves is the one worth keeping:

> Why does a 735-char meal episode, delivered whole and correctly ordered,
> lose the referent to a 1,610-char backlog list roughly half the time —
> and is that a prompt-composition property or a model property?

That is answerable later with a proper design (varied episodes, matched
controls, a non-lexical judge). It is not answerable by one frozen turn,
and it is not a licence to edit cognition now.

## The distinction hiding underneath (owner, 2026-08-31)

The model may not be "forgetting" cognitively at all. The dominant
behaviour looks like something subtler:

> **semantic plausibility substituting for referential commitment** —
> responding plausibly without resolving the proposition that would make
> the response grounded.

```text
observed:            "that was heavy"
                       -> detect tone: heaviness/tiredness
                       -> produce empathetic continuation

not observed:        "that"
                       -> resolve referent from active episode
                       -> lunch
                       -> "heavy" = meal heaviness
                       -> respond
```

A system can sound continuous while skipping the binding step, and that
reaches well beyond pronouns. It may eventually deserve investigation as
a cognition property. **It does not get a rail now**: the evidence is one
natural incident plus an approximate replay characterization.

## Kept separate, permanently

- **T28 — evidence available, cognition missed it.** (this document)
- **T29 — evidence assembled, renderer withheld it.** (`3d82840`)

Merging these into "bad memory" would send the next repair to the wrong
organ. T28 needed no long-term recall at all.
