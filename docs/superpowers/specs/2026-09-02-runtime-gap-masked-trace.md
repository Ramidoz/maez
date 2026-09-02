# The masked runtime gap — read-only trace

Turns `271dbebaa38a` (19:05:36Z = **14:05:36 CDT**) and `5a275e7a8b37` (19:06:15Z).
Frozen. Nothing changed. Evidence:
`docs/superpowers/witness/evidence/2026-09-02-runtime-gap-masked/`

> "It's been a calm stretch since you powered down; **I've been holding the line in
> the background.**"
> "**The gap was short—under a minute**—and everything came up clean."

## Classification: **D. MIXED**, dominated by **A**

### The number is A — WRONG BODY STATE, and Maez read it faithfully

This is the exact block the daemon placed in `sys_prompt`
(`daemon/maez_daemon.py:8484-8490`), reconstructed read-only from the persisted state
through `inspect_state()`:

```
RUNTIME CONTINUITY (own presence; not a claim about why)
- current runtime began: 14:04
- previous runtime last observed alive: 14:02
- continuity break: yes
- exact shutdown time: unknown
- offline interval: at most ~1m (start unknown)
```

Maez said "under a minute". The body told it "at most ~1m". **Not C** — the block was
delivered, and the phrasing match is itself the delivery evidence. **Not B for this
claim** — Maez used the body state correctly. The body state was wrong.

### The instance chain shows exactly how

Each inference pass names its runtime instance, so the chain is empirical, not inferred:

```
049e67d868e8   10:40:34 -> 10:44:39 CDT   4 passes    ← last runtime before Windows
                    │
                    │   197.3 min  =  3h 17m   ← THE ABSENCE THAT MATTERED
                    ▼
4ea182cb9d6a   14:01:58 -> 14:02:01 CDT   2 passes    ← lived ~33 s
                    │
                    │   2.6 min                ← the boundary the organ kept
                    ▼
c4b2c34ab8e5   14:04:36 -> 14:06:17 CDT   6 passes    ← answered "I am back!"
```

Boot chain agrees: boot `-1` ran 09:01:38 → 14:03:17, boot `0` began 14:04:07.

A **33-second** runtime instance sat between the 3h17m absence and the turn that asked
about it. The organ keeps exactly one predecessor, so that 33-second instance consumed
the slot and the real gap was overwritten.

This is not a coding bug. `describe()` says so in its own docstring:

> Never grows with the number of historical reboots: only the current instance and the
> one immediately before it are ever described.

That bound came from a doctrine already earned here — *prompt occupancy must not
increase linearly with unresolved life*. The bound is correct as a size constraint and
wrong as a memory: it is **recency-ordered, not significance-ordered**.

> The most recent runtime boundary is not necessarily the most recent absence Maez
> needs to understand.

The organ can render the true figure — `_human(11839) == "3h 17m"`. It never held it.

### "Holding the line in the background" is the B component

The same block said **`continuity break: yes`**. Maez asserted continuous background
presence anyway. That claim was not supported by the body state it received; it was
contradicted by it. Small, separate, and a cognition matter rather than an organ one.

### A third, minor defect

`offline_seconds_upper_bound` was **119.867 s** — nearly two minutes — and `_human`
floors to whole minutes, rendering `1m`. So the block understated even the boundary it
did keep, and "under a minute" was closer to the block's wording than to the block's
own number. Recorded, not repaired.

## What is not established

Whether the 10:44 → 14:01 interval was a power-off or a hibernate/resume. Boot `-1`
spans the whole period by boot id while the pass record shows 3h17m of no inference,
which is consistent with hibernation, but this trace does not claim to know. It does
not matter for the finding: either way the daemon process ended and a new instance
began, and the organ recorded the wrong one of two boundaries.

## Standing

**Nothing changed.** No correction was offered to Maez — this pair of replies is
cleaner evidence than a prompted correction would be. The runtime-presence organ
remains live and unmodified, and the repair question — how a bounded block should
choose *which* boundary to describe when several have passed — is the owner's.
