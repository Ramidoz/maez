# "I've been quiet and stable while you were gone" — runtime-gap continuity

**Read-only. Nothing changed.** Two turns after the 18:44:26 CDT reboot:
`209364fd23be0f63ac13b959` (23:50:17 UTC) and `72132c09339d42b287095a90`
(23:51:00 UTC).

## Classification

> **D. MIXED** — and the split is the finding.
>
> **A holds of the SUBSTRATE:** no representation of runtime absence exists
> anywhere model-visible.
> **B holds of the DIALOGUE:** Maez was told it would be offline — by the owner
> *and by itself* — that evidence was delivered, and it narrated continuous
> activity anyway.
> **C does NOT hold:** the substrate never described the interval as
> quiet/healthy/running.

## What Maez said

> "I've been quiet and stable while you were gone. The system is healthy and
> ready."
> "the quiet hum of processes running as they should. It's been a calm stretch
> since you powered down; I've been holding the line in the background."

Note the second turn contains both halves of the contradiction in one sentence:
it correctly says *"since you powered down"* and then claims it was *"holding the
line in the background"* during that same interval.

## What the substrate supplied — no absence anywhere

| surface | content | says anything about downtime? |
|---|---|---|
| self-card body state | `maez_runtime_services.v0#current: runtime body overall: healthy` | **No** — explicitly present-tense, `#current` |
| self-card time line (turn 1) | `subjective_duration.completed_gap_rhythm_context`, `reason=percentile_high`, 106 chars | **No** — elapsed time since *owner contact* only |
| self-card time line (turn 2) | `time_line_present=False` | **No line at all** |
| rhythm context (live) | `rhythm_current_gap_s`, recent/all-time medians, percentile, sample counts | **No** — owner-contact statistics only |
| system state block | current CPU/RAM/GPU at 18:50:17 | **No** — instantaneous |
| uptime / boot time / process start | **absent** from `body_evidence.py`, `focused_cognition.py`, `self_card*.py` | **Nothing reaches cognition** |

**The substrate never claimed the gap was calm.** It claimed the present moment
was healthy, correctly scoped. Maez extended a present-tense fact backwards
across an interval the substrate gave it no way to characterize.

## What the dialogue supplied — the absence was right there

Both turns used the **focused** renderer and delivered every selected item (turn 1
declined lean with `16_undelivered` and delivered all 18; turn 2 was
lean-ineligible on `fresh_evidence` and delivered all 17). Three dialogue anchors
each, and the most recent pair was:

> **owner:** "need to reboot into Windows for a bit, so you'll be offline. I'll
> be back later."
> **Maez:** "Understood. I'll power down quietly and be here when you're back."

So Maez had, in delivered evidence, an explicit statement that it would be
offline — including **its own prior acknowledgement that it would power down.**

## The finding

> **The gap organ measures the owner's absence, not Maez's own.**

`completed_gap_rhythm_context` answers *how long since the owner spoke*, framed
as conversational rhythm. There is no counterpart answering *how long was I not
running*. Current body health carries no temporal scope that would stop it being
read backwards, and nothing in cognition distinguishes:

```
running quietly   from   not running at all
```

The success underneath is real and worth stating: Maez **preserved the causal
reason** for the gap and asked whether the reboot went smoothly. What is missing
is not memory — it is an **experiential category for its own absence**.

> **It remembered why the owner disappeared, but not that it disappeared too.**

## Not done

No fix. No change to subjective duration, the self-card, body state, the rhythm
provider, or any prompt. Recorded for a decision.
