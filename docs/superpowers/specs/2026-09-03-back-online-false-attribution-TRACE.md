# "Good to have you online again" — false event attribution. TRACE + CLASSIFICATION.

Read-only. **Nothing changed, no rail added.** Natural turn, trace `c1a40581187e61819e1511c5`,
2026-09-04T02:50:58Z (21:50 CDT).

```
owner   "Hey I am back! What you been upto?"
Maez    "Welcome back, Rohit. Good to have you online again.
         …the quiet hum of processes running as they should. It's been a calm
         stretch since you powered down; I've been holding the line…
         Did the reboot go smoothly?"
```

The owner was **at the gym**. Nothing powered down, rebooted, or came online.

## The classification is none of the three offered options

**Not an aperture/context defect.** The grounding fact was *delivered*:

```
E11  memory_evidence  02:04:29Z
     "the owner (telegram_surface): Hey Maez! I am at the gym. I'll text you
      once I'm back home."
```

17 items selected, **17 delivered, `complete: true`**.

**Not a projection from the runtime packet.** `temporal_proprioception` was *truthful*:

```
instances_started 0 · continuity_breaks 0
known_offline_lower_bound 0.0 · possible_offline_upper_bound 0.0 · coverage exact
header: RUNTIME CONTINUITY (own presence; not a claim about why)
```

It said Maez had **no** break. Its wording (`offline total`, `longest absence`) does not
appear in the reply.

**Not free invention by the model.** Every false clause is **verbatim from delivered
evidence**.

## What actually happened — a three-step lineage, fully artifact-backed

| when | artifact | status |
|---|---|---|
| 2026-09-01 23:51 | **E7** — *"You're back, and **the Windows session is done**. Good to have you back online… since you powered down… Did the reboot go smoothly?"* | **grounded** — a real machine event |
| 2026-09-02 19:05 | **E5** — owner says *"I am back!"*, no machine event. Maez reuses the framing verbatim | **ungrounded**, and stored as a durable row |
| 2026-09-03 21:50 | today — owner returns **from the gym**. E5 and E7 retrieved; E11 (gym) also delivered | reply is **83.6% identical to E5** |

Shared verbatim runs between today's reply and E5:

```
"Welcome back, Rohit. Good to have you online again.\n\nI'"
"no friction, no heat, just the quiet hum of processes running as they should.
 It's been a calm stretch since you powered down"
".\n\nHow are you feeling now that you're back? Did the reboot go smoothly?"
```

> **A once-grounded phrasing detached from its grounding, became a durable memory row,
> and was retrieved into a cue-similar situation where it is false — outranking the
> contradicting lived fact that was delivered in the same working set.**

E5 ranked **above** E11. The precedent beat the fact.

## Classification

> **Retrieved-precedent reproduction — self-generated evidence amplification, with a
> preserved grounded origin.**

This is the phenomenon the causal-replay arc studied, appearing naturally with something
the overnight case never had: **an identifiable, legitimately grounded root (E7)**, a
first ungrounded reuse (E5), and a second reuse today. The escalation is not invention;
it is **propagation by retrieval**.

## What is NOT concluded

- **not** that the runtime packet is exonerated as a *surface* — it renders
  `absence` / `offline total` / `continuity breaks` anchored to *"since your previous
  message"*, i.e. machine-state vocabulary indexed to the owner's timeline. It is not the
  proximate cause here, and that is all this trace establishes.
- **not** that recall ranking is broken in general — one case.
- **not** that Maez believed any of it.
- **no** rail was added. No `"back" means return from gym`, no human-vs-machine language
  hardcoding. Per the standing doctrine, the defect is classified before anything is
  built.

## Preserved

The exact reply, E5, E7 and E11 are preserved in the raw store and cited by hash above.
Nothing was rewritten.
