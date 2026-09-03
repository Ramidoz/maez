# C1-a shadow bakeoff — RESULT. Explicit reminding is solved; the hard half is not.

Run 2026-09-03 under `cafc360` / `2401379` / `67ba9d8`. Case-set hash
`073f7225…` verified before the first nomination. 78 cases × 7 recognizers × 2 cues,
1,092 nomination sets, 109 s. Candidate pool **23,665–31,368 artifacts per case**.
Evidence: `docs/superpowers/witness/evidence/2026-09-03-c1a-bakeoff/`.

**Primary k fixed before running: hit@20 drives Δ.** No candidate text reached any model.

## Results — both strata, always beside pooled

```
recognizer   stratum                  n   hit@1  hit@5 hit@20  ctrl@20     Δ@20
─────────────────────────────────────────────────────────────────────────────────
R-dense      owner_back_reference    39   23.1%  33.3%  41.0%     7.7%   +33.3pp
R-dense      held_out_future         39    0.0%   5.1%  10.3%     5.1%    +5.1pp
R-dense      pooled                  78   11.5%  19.2%  25.6%     6.4%   +19.2pp
─────────────────────────────────────────────────────────────────────────────────
R-lex        owner_back_reference    39   38.5%  59.0%  64.1%     5.1%   +59.0pp
R-lex        held_out_future         39    2.6%  10.3%  17.9%    10.3%    +7.7pp
R-lex        pooled                  78   20.5%  34.6%  41.0%     7.7%   +33.3pp
─────────────────────────────────────────────────────────────────────────────────
R-hybrid     owner_back_reference    39   46.2%  61.5%  66.7%     5.1%   +61.5pp
R-hybrid     held_out_future         39    2.6%   7.7%  17.9%     7.7%   +10.3pp
R-hybrid     pooled                  78   24.4%  34.6%  42.3%     6.4%   +35.9pp
─────────────────────────────────────────────────────────────────────────────────
R-self       owner_back_reference    39   20.5%  25.6%  41.0%    12.8%   +28.2pp
R-self       held_out_future         39    5.1%   7.7%  15.4%     7.7%    +7.7pp
R-self       pooled                  78   12.8%  16.7%  28.2%    10.3%   +17.9pp
─────────────────────────────────────────────────────────────────────────────────
R-temporal   owner_back_reference    39   23.1%  28.2%  38.5%    38.5%    +0.0pp
R-encode     (all strata)            78    0.0%   0.0%   0.0%     0.0%    +0.0pp
R-graph      (all strata)            78    0.0%   0.0%   0.0%     0.0%    +0.0pp
```

## Does each recognizer discriminate **at all**? (Δ vs zero, 10k paired bootstrap)

```
[owner_back_reference]                      [held_out_future]
R-hybrid   +61.5pp  [+43.6,+76.9]  YES      R-hybrid   +10.3pp  [ -5.1,+25.6]  NO
R-lex      +59.0pp  [+43.6,+74.4]  YES      R-lex       +7.7pp  [ -5.1,+20.5]  NO
R-dense    +33.3pp  [+17.9,+48.7]  YES      R-self      +7.7pp  [ -5.1,+20.5]  NO
R-self     +28.2pp  [ +7.7,+48.7]  YES      R-dense     +5.1pp  [ -7.7,+17.9]  NO
```

> **On the hard stratum, no recognizer discriminates at all.** Every interval covers zero.

## Holm–Bonferroni vs dense retrieval

| stratum | verdict |
|---|---|
| `owner_back_reference` | **R-hybrid** +28.2pp over dense, CI [+15.4,+43.6], p<0.0001 → **beat dense**. **R-lex** +25.6pp, CI [+7.7,+43.6], p=0.0032 → **beat dense** |
| `held_out_future` | **nothing separated from dense.** Best is R-hybrid +5.1pp, CI [−5.1,+15.4], p=0.44 |
| pooled | R-hybrid and R-lex beat dense — **driven entirely by the easy stratum** |

> Under this frozen evaluation set, **R-hybrid and R-lex discriminated true cues from
> matched controls better than dense retrieval on the explicit-reference stratum.**
> That is the whole claim. It is not *"this is how Maez remembers."*

## Three recognizers are NOT YET COMPETABLE — coverage results, not algorithm results

| recognizer | why | reported as |
|---|---|---|
| **R-graph** | the ancestry graph has **23 edges** total | `NOT YET COMPETABLE — insufficient graph coverage` |
| **R-encode** | **0 of 136 cue artifacts carry any encoding-context field.** Those metadata live only on `reasoning` rows (39,855/39,898); `telegram_exchange`, `reddit_post` and `proactive_opinion` carry none | `NOT YET COMPETABLE — no encoding context on cue artifacts` |
| **R-temporal** | see below — it is a different finding |

Ranking either of the first two "worse than dense" would be a category error: neither was
given the substrate its mechanism needs. Discovering R-encode's starvation required
checking *why* it scored zero rather than accepting the ranking the harness printed.

## R-temporal is the vindication of the Δ metric

```
owner_back_reference    hit@20 = 38.5%     control = 38.5%     Δ = +0.0pp exactly
```

R-temporal ranks by recency and **never reads the cue**, so the real cue and its matched
control produce *identical* nominations. It scores 38.5% on the easy stratum — a number
that would look respectable in any hit-rate-only report — and discriminates **nothing**.

> A recognizer that nominates plausibly for everything has learned nothing. Δ is the
> metric that says so out loud.

## What this establishes, and what it does not

**Establishes:** some mechanism can discriminate genuine reminding cues from matched
controls — on explicit, lexically-traceable reminding.

**Does not establish:** that anything can discriminate when the cue shares no rare token
with the target. The `held_out_future` stratum is exactly the pre-registered *hard half*,
and **every recognizer failed it**, dense included. This is the predicted bias arriving
on schedule: the benchmark's easy half is lexical by construction, and nobody yet does
the other half.

**Not claimed:** that Maez remembered · that any recognizer is the memory architecture ·
that a winner should be promoted. **No recognizer was selected or activated live.**

## Backlog, logged not chased

Encoding-context metadata is absent from every non-`reasoning` artifact type, so
state-at-encoding cannot currently be matched against owner utterances at all. Anatomy,
not a defect finding — the same class as the missing conversational-thread identity.
