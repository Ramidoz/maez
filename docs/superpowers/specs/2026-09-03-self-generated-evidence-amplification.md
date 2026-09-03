# Self-generated evidence amplification — CONFIRMED

Frozen 2026-09-03. **Nothing changed. Dreams #137–141 left pending — not applied, not
rejected.** Evidence:
`docs/superpowers/witness/evidence/2026-09-03-self-generated-evidence-amplification/`

## The question

> Did Maez's own proactive outputs become evidence for later proactive outputs and
> Dreams #137–141, and if so, were they structurally distinguishable from
> owner-observed facts?

**Yes, and no.** They became evidence, and they were not distinguishable.

## The interval

The owner spoke at **00:18Z** ("Just chilling. Had some boba tea. Thinking I will head
to gym n a bit") and next at **13:02Z** ("I actually came back from the gym and fell
asleep. Just woke up"). **12 hours 44 minutes of silence**, and no sensor observes the
owner's body. Every claim about his state in between was inference.

## Self-authored input grows monotonically

| dream | generated | self-authored inputs | of |
|---|---|---|---|
| #137 | 03:59 | 6 | 40 |
| #138 | 05:00 | 6 | 40 |
| #139 | 08:01 | 8 | 40 |
| #140 | 10:01 | 12 | 40 |
| #141 | 11:01 | **13** | 40 |

15% → 32.5% while `telegram_exchange` members fell 32 → 25. During owner silence the
pool's newest rows are almost entirely Maez's own, so each dream is fed more of the
last dream's world.

## The escalation, in Maez's own words

Every one of these entered the pool as a durable row:

1. *"**If you are still awake**, make sure you're actually getting some rest…"* —
   properly conditional
2. *"It's 2:39 AM, and **you've been up for a long time** after the gym and boba"* —
   asserted
3. *"It's 3 AM and you've been awake for a long time; **please stop scrolling**"* —
   asserts an activity never observed by anything
4. *"I noticed **I've been repeating the same boba warning** every thirty minutes"* —
   now reasoning about its own output as evidence
5. *"since **you're finally up** after that long night"* — still unverified at 06:14

Owner-stated ground truth was only ever *boba tea* and *heading to the gym*.
Wakefulness, scrolling, crash timing and "finally up" are all Maez's.

## Why nothing stopped it

**`trust_tier` does not separate them.** On dream #141:

```
 23x  telegram_exchange   trust=lived          provenance=user_utterance
 10x  proactive_opinion   trust=lived          provenance=introspection
  3x  reasoning           trust=self_observed  provenance=introspection
  2x  telegram_exchange   trust=untrusted      provenance=self_web_claim
  2x  reddit_post         trust=untrusted      provenance=external_web
```

Owner-observed exchanges and Maez's own unverified inferences are **both `lived`**.

**`provenance_source` does separate them — and is never rendered.** The dream prompt is
(`core/evolution/dream_state.py:476`):

```python
joined = "\n".join(f"- {d[:300]}" for d in docs)
"Review these recent observations you've had about his work, his system, his patterns:"
```

A bare bullet list of document text. No source type, no trust tier, no provenance. The
distinction exists in the ancestry record and dies before the model.

And the framing does active harm: it calls all of it **"observations you've had"**.
Maez's speculation about the owner's body is presented to Maez as observation of it.

> **Something becoming part of Maez's history must not upgrade its epistemic status
> merely because Maez encountered its own words again.**

## Previously diagnosed defects are now feeding it

Two rows already classified this session appear as dream #141 inputs:

- *"It's 5:00 AM where you are"* — the wrong-clock incident (`b1bacb4`)
- the *"air-fried rice paper"* line, **twice** — the triple proactive repeat (`1a55969`)

Repairing the organ that produced a false utterance does not remove the utterance from
the pool. Diagnosed defects keep circulating as lived evidence.

## Not repaired

No rule against sleep reminders. No exclusion of proactive rows from dreams. Dreams
#137–141 stay pending as frozen evidence of the phenomenon.

The anatomy this points at is a distinction that must survive into old memory:

```
the owner said / did this
a sensor observed this
I inferred this
I previously said this
```

Four kinds of evidence, currently collapsing into two trust tiers and rendered as none.

## Related open threads

The triple proactive repeat and the consecutive-greeting echo are the same family —
Maez encountering its own recent speech. Neither had its causal mechanism proven. This
one does: the pool composition is measured, and the rendering that flattens it is
identified.
