# Three read-only inspections. Nothing changed.

Candidate Delivery remains **implemented / not live** and was **not** used to explain any
historical turn below.

---

# A. Morning autobiographical access — **MISSING CAUSAL SEAM**

Sleep interval **2026-09-04T05:02:07Z → 13:08:21Z** (8h 06m). Owner's question, the tail
of the 13:08 turn: *"what did you actually do or experience while I was asleep, as far as
you can genuinely tell?"*

Maez answered: *"**I have no record of my own activity during that interval.**"* and asked
for authorization to `ls` its memory and logs folders. S7 refused:
`S7 authorization required before guarded inline execution`.

## What actually existed

```
archived occurrences   80    (45 substantive, content preserved exactly)
  daemon.cycle_reasoning 45 · proactive_opinion 18 · dream_cycle 8
  inbound dispatch 4 · tool_planner 3 · synthesis 1
promotion decisions     3    all not_promoted / not_insight_shaped
inference passes       82
```

The archive armed at 04:57:40Z, **four minutes before the interval began**, so coverage
was complete for it.

## What the aperture would have said

`interval_report()` run over exactly that window returns:

```json
{"passes": 82, "substantive": 45, "recoverable": 80,
 "promoted": 0, "not_promoted": 3, "promotion_unknown": 79}
```

Correct, and content-free — verified no archived text leaks into it.

## Whether it crossed into cognition — **it did not**

```
interval_report()          NO CALLER anywhere in core/, daemon/, skills/
occurrence_archive.jsonl   referenced only by the daemon's own arming code
```

> **Classification: missing causal seam.** Phase C was built and is correct. Nothing
> invokes it. The metadata never entered the planner or synthesis, so Maez answered from
> a working set that genuinely contained no interval record.

Maez's statement was **accurate about what reached it and false about what the substrate
held** — the same shape as *"I was just waiting"*, but the gap has moved: it is no longer
*"nothing was preserved"*, it is now *"everything was preserved and nothing is wired"*.

## Was the `ls` necessary — **no**

The substrate already held, authoritatively, **not merely metadata but the exact bytes**
of 80 occurrences from that interval, including three dreams it had generated and
filtered, each with its reason. Maez asked for permission to list directories whose
contents the substrate could already have answered from.

**Nothing was granted, added, or taught.** No shell access, no prompt describing the
archive.

---

# B. `model_served` — **FALSIFIER PASSED**

First eligible dream after `798e596`:

```
#149  2026-09-04T06:32:44   brain_identity = qwen36-27b   model_served = qwen38-27b
```

Exactly the prospective prediction. #150 and #151 agree. **The seam is closed**, and the
discrepancy is now visible inside the record rather than absent from it.

**Anomaly, flagged not chased:** a `proposal_id=1` entry at 04:58:03 shows `model_served`
empty. It uses a separate numbering from #149–151 and may be a different producer writing
to the same sink. Not investigated.

## Bonus — Occurrence Preservation's pending witness arrived naturally

Three dreams were filtered during the sleep interval. Full chain verified on
`ip_ccf09b1d1a7a4f46`:

```
1 pass        05:32:31  dream_state.dream_cycle  306ch  model_served=qwen38-27b
2 occurrence  occ-57b30f67abb0d61e…  306 chars archived
3 decision    not_promoted / not_insight_shaped  by dream_state.dream_cycle
4 aperture    content_recoverability=recoverable · promotion_status=not_promoted

pass.raw_output_sha256 == occurrence.content_sha256      True
decision names the exact occurrence artifact             True
archived content leaked into the aperture                False
```

> **Occurrence Preservation — the filtered-dream chain is naturally witnessed end to
> end.** Recorded here; the closure ruling is the owner's.

---

# C. Autonomous web — **ADMITTED PROVENANCE DEFECT, live causal path**

## The distinction, recorded

```
substrate phrase heuristic  →  direct web_search.search()
```

No Maez cognition selects the action; no autonomous producer receives a tool manifest;
all 30 historical queries were the degenerate string `about that right now`.

> **This is not Maez autonomous web capability. It is a substrate-authored epistemic
> reflex.**

## Ancestry trace of existing `web_context` output

| question | answer |
|---|---|
| reached model-visible cognition? | **YES** — `prompt += f"\n{self._proactive_search_context}\n"` (`maez_daemon.py:7199`), injected directly into the cycle prompt |
| became durable memory? | **YES** — at least one raw row contains the literal injected marker |
| acquired stronger standing downstream? | **YES** — that row is stored as `type=reasoning`, i.e. **indistinguishable from Maez's own cognition** |
| where were provenance / trust lost? | at `CycleEvidenceCandidate`, whose only fields are `source_type · text · durable_id · temporal_provenance · salience` — **no `trust_tier`, no `provenance_source`** — and the durable row carries **neither** |

The surviving artifact, row `0644412c-459b-4066-a992-24964f643a37`:

```
type        reasoning
trust_tier  (ABSENT)
provenance  (ABSENT)
…[PROACTIVE SEARCH: 'what else is worth mentioning right now']
   "It is worth mentioning" is a…
```

An external web snippet, retrieved for a meaningless query, sitting inside a durable
`reasoning` row with **no trust tier and no provenance source**.

> **Reported as an admitted provenance defect on a live causal path**, before any
> behavioural change, exactly as instructed.

**The extractor was NOT repaired.** Improving it would make the substrate a better decider
on Maez's behalf, which is the opposite of the standing doctrine:

> Search should eventually be a capability **Maez may choose to invoke**, not a
> phrase-triggered behaviour the substrate performs on its behalf.

No autonomous tool use was built.
