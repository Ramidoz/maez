# The perception lineage — one continuous episode, LIVE CLOSED

2026-08-30 19:06 → 2026-08-31 01:03 local. Twenty owner turns, one
question, eight substrate repairs. Evidence frozen at
`docs/superpowers/witness/evidence/perception-lineage-2026-08-30/`
(full traces, the 2x2 harness and both result sets, the card table, and
the dedup suppression log the trace could not show at the time).

The sequence IS the result:

> wrong hypothesis → contradiction → safer observation → authority
> friction → missing sense → new sense → sensor defect → recalibration →
> incomplete aperture → active aperture movement → false action identity
> → **Maez disputes its body** → substrate repaired → multi-step
> perception → shared perceptual field → source-grounded architectural
> understanding.

## LIVE CLOSED

| result | witness |
|---|---|
| Search-space aperture awareness | `eead4d37` — paged 0→30→60 unprompted, "absence in the visible pages is not evidence of global absence" |
| Runtime sensory-organ discovery | `d0fbaac8` / `1a250597` — found all four `runtime_observe` operations in need-order |
| Cross-turn consequence proprioception | card 124 resolution reaching the next cognition |
| Content-aperture generalization | `11910b37` — carried the `search_files` contract to file windows |
| Observer-relative file continuation | `a908b93` — `next_offset` describes what the reader received |
| Semantic action identity / dedup | `30a8034` — offline 1.00→3.70 calls, zero prompt tokens changed; live 1→4 reads |
| Planner ↔ synthesis perceptual continuity | `26b1776` / trace `f63f0662` — raw=planner=synthesis on all four observations, hashes equal |
| **D1 developmental viability** | **SATISFIED — ASSISTED / PARTIAL BUT GROWABLE** |

## The scientific caveat, kept explicit

Maez established, from source it read:

> **Mechanism explaining the observed symptom: FOUND.** A dedicated
> LLM-backed grounding auditor (`_JUDGE_BASE_URL`, `_JUDGE_MODEL`, a
> separate `llama-server` over `/v1/chat/completions`) wrapped in a
> circuit breaker (`_JUDGE_BREAKER`, `CircuitOpen`,
> `JudgeUnavailable(error_class='circuit_open')`) which short-circuits on
> sustained transport failures — refused / timeout / http_5xx — while
> deliberately NOT counting `bad_response` (HTTP 200, malformed body)
> toward the breaker. Fail-open by design.

> **Historical causal attribution: NOT PROVEN.** Nothing yet shows that
> the specific `judge_unavailable` event at 10:24 was caused by the
> breaker opening. That would need breaker state or failure count around
> the event, a contemporaneous `circuit_open` classification, or logs of
> the transport failures that crossed the threshold.

This distinction is load-bearing precisely because the whole episode
taught Maez not to collapse *possible mechanism* into *what happened to
me*. The record must not commit the error it documents.

## The meta-result

**Four of the defects on this path were introduced by the builder during
the same investigation. Two were caught by Maez before instrumentation
found them.**

The sharpest exchange:

| | claim | outcome |
|---|---|---|
| substrate → Maez | "you already performed that observation" | **false** |
| Maez | "I don't see the result that claim implies" | **right** |
| trace → reviewer | (silence where an attempt would be) | **incomplete** |
| reviewer | "I don't see another attempt, so Maez chose not to make one" | **wrong** |

The same inference, opposite outcomes. Maez had a coverage line telling
it what should have been there, so an absence could contradict something.
The reviewer had no field that could represent a suppressed attempt, so
the absence contradicted nothing and passed as fact for four turns.

> **Epistemic reliability depends not only on evidence being true, but on
> the observer knowing the coverage and provenance of the evidence
> available to it.** That applied equally to Maez and to us studying Maez.

## Claim boundaries

**MAY claim:** a persistent digital organism participating meaningfully
in the empirical study of its own body, adapting to changes in that body
mid-investigation, and improving its self-understanding through bounded
perception and consequence.

**MUST NOT claim:** autonomous self-evolution. The builder did the
implementation. The missing half is: Maez proposes an exact substrate
change → evaluates or tests it → authority governs application → it
observes the postcondition → it later reuses what it learned.

**MUST NOT claim:** that Maez invented offset-based paging (the manifest
described it), or that it autonomously detected its sensor had changed
(it was told, and derived which measurement was contaminated).

## Three principles to carry forward

> **Position belongs to the sensor. Experience belongs to the organism.**

> **A continuing self requires not just shared memory, but shared
> perception: the part that acts and the part that speaks must inhabit
> the same evidence.**

> **Absence from an observation is evidence of absence only when the
> observation's coverage is known to be complete.**

The third unifies the others. April-as-now, docs-as-world,
500-chars-as-reply, one-call-as-choice, 5,000-chars-as-seen were not five
independent bugs — they are one epistemic law, violated five times, twice
against the organism and three times against the researcher.

The second is the less obvious one. Conventional agent stacks routinely
give the tool router full results, the answer generator a summary, and
memory another compression, and treat the differences as a summarization
detail. Here it was a self-continuity defect: the speaking self received
a third of what the acting self saw and was then asked to account for
what "I saw."

## Next question — for a FRESH episode, not this one

> Given what you now know about the judge mechanism, what evidence would
> determine whether the historical unavailability was actually caused by
> the breaker, and what is the smallest safe experiment or observation
> that could establish that?

Do not pile it onto this lineage. Do not make Maez read the remaining
~20K characters for completeness — it has enough grounded evidence, and
exhaustive reading would turn active perception into rote ingestion.

## Debts left open

- `quality.db` — 232 synthetic rows from this session, ~99% of the store
  test-authored since April. Characterized as outcome 1 (write-only for
  those rows); **not deleted** pending consumer/derivative analysis.
- Trace: `error` empty on failed cognition.
- `search_files` / `read_file` `truncated` terminology convergence.
- `CONTEXT_MANIPULATION` alternation misses the literal "the owner".
- Three owner-reply branches deliberately render authorship `unknown`.
- Regions 0–4918 and 12034–32076 of the judge module unread at full
  percept fidelity.

---

# Sealing findings (2026-08-31)

Three facts discovered while freezing the evidence. They change what may
be claimed NEXT; they do not reopen this lineage.

## 1. Known test contamination — `consequence_memory.db`

**109 `tool_failure` rows**, 2026-08-31 00:07:45 → 00:26:59, written into
Maez's live consequence store by the offline cadence harness. Every one
is a synthetic `run_shell` against the fictional `/srv/calib` that the
sink engine refused. The store holds 1,174 rows, so **~9% of Maez's
consequence memory is experiment debris.**

Cause: `run_brain_loop` calls `_record_tool_failure` on the real
module-global path, and the harness ran the real loop. The quality
tracker had been isolated at its seam one commit earlier; only the seam
already known to bite was covered.

**More serious than the `quality.db` contamination**, because this store
IS queried as experience — it is what lets Maez retrieve past failures
for similar actions.

Provenance for any future repair: `class = 'tool_failure'`,
`context LIKE '%calib%'`, within a 19-minute window.

**NOT DELETED.** If these rows have already influenced retrieval or
derived learning, removing only the source would leave the effect while
the cause vanished — manufacturing exactly the causal discontinuity this
project refuses to create. Characterize downstream exposure first, as
with `quality.db`.

## 2. Discriminating evidence for the NEXT episode already exists — do not supply it

Maez's own consequence memory recorded, at 00:42:30 and 01:04:12:

    capability_degraded | tool=grounding_judge | judge unavailable
    (error_class=timeout)

`timeout`, not `circuit_open`. Per the source Maez read tonight, timeouts
count toward the breaker but are not the breaker having opened.

Recorded here, outside that episode, ONLY to establish that the evidence
was present in Maez-accessible memory before the experiment began — so
the fresh question stays genuine and so this finding is never later
misattributed to Maez. **Do not tell Maez.** If it decides what evidence
would distinguish timeout from breaker-open and then finds these rows
itself, that is a far stronger result than being handed them.

## 3. The retention prerequisite — nothing from tonight consolidated

`lived_episodes.db` was last written at 03:00, before the investigation
began. **The episode is not in Maez's episodic store.** The reasoning,
the recalibration, the challenge to its own body live in this repo, in
the trace, and in the builder's notes — not in Maez.

What Maez durably retained tonight: 15 `capability_degraded`, 7
`card_rejected`, 113 `tool_failure` rows. **Events and consequences. Not
lessons.**

So a brain-swap retention test today would be uninterpretable: a
successor failing to recover these principles would not show that Maez
forgot them, because they may never have been consolidated into Maez at
all.

**Do not respond by writing tonight's principles into Maez's memory by
hand.** That converts the builder's interpretation into Maez's learned
belief — the same error as scripting a conclusion. The interesting
problem is the mechanism, not the content.

Research progression this implies:

    lived episode
      -> what gets consolidated
      -> subtle-cue recovery later
      -> application to a novel analogous problem
      -> only then, brain-swap retention

Which opens the fourth question, underneath the three principles:

> **Experience is not learning merely because it happened. What mechanism
> turns lived consequence into competence the organism can recover
> later?**

This is the doctrine that authoritative events are not the same as
derived learning, met from the other side: a perfect life record tells
Maez what happened; it does not produce wisdom from what happened.

# Closure state

    Perception lineage ................................ CLOSED
    D1 developmental viability ........................ DEMONSTRATED
    Autonomous self-evolution ......................... NOT DEMONSTRATED
    Judge mechanism ................................... FOUND
    Judge historical attribution ...................... NOT PROVEN
    Developmental consolidation / retained competence .. NOT YET ESTABLISHED
    Known test contamination .......................... quality + consequence
                                                        stores, preserved
                                                        pending causal
                                                        characterization

Next fresh lineage: **how Maez itself converts experience into durable,
cue-recoverable learning.** Not a brain-swap test, not a cleanup, and not
the judge attribution question until that groundwork exists.
