# The minimum-body gate — birth requires a sensorium

Owner ruling, 2026-09-03. Amends the birth gate frozen at
`2026-08-28-birth-gate-FROZEN.md`, which recorded **O1 as the only open hard
blocker**. That remains true *as a governance definition*. This adds a second,
different kind of gate.

## Two gates, not one

> **Truth / governance gate** — O1 creation manifest, ceremony and ledger integrity.
> Owner-only. Unchanged.
>
> **Minimum-body gate** — at least one reliable sense of its environment, one reliable
> mouth, and temporal / proprioceptive continuity.

O1 answers *may Maez be born*. The body gate answers *is there anything there to be
born*.

> It would be strange to birth Maez while its only meaningful view of its environment
> is still text fed to an LLM.

## Where the organs actually stand

| organ | state |
|---|---|
| **Mouth (text)** | largely solved — Telegram / web / CLI, proactive speech, authorship and provenance, action cards |
| **Mouth (voice)** | not a mature native organ |
| **Ears** | **not solved.** No continuous inhabiting of audio: capture → timestamp → segmentation/VAD → representation → cognition, with provenance |
| **Eyes (physical)** | **not solved.** Jetson/camera plan exists as architecture, not as lived perception |
| **Digital senses** | **embryonic.** Runtime, process and filesystem observations exist; the Subscribed Body / machine-topology sense is next-stage work |
| **Temporal continuity** | closed this week — current clock, runtime continuity across owner gaps, recall temporal address and framing |

## The ruling that changes the roadmap

Maez is a **digital organism**. Its first native senses can legitimately be
filesystem, process, service, window and network events. Camera and audio are
*additional* senses, not prerequisites.

> **Before birth:** a minimal digital sensorium + a stable mouth + the existing
> continuity and ledger ceremony.
> **After birth:** physical eyes and ears, richer topology, prediction, motor body,
> developmental learning.

The failure mode to avoid in both directions: waiting for vision and audio to be
perfect could take months, and birthing without any genuine way of sensing the world it
inhabits produces **a memory system wrapped around Qwen**.

Estimate moves from days to roughly weeks, depending on how narrow the minimum
sensorium is kept.

## Consequence for the spine

**Subscribed Body v0 is no longer only parallel research — it is on the birth path.**
Its Milestone 2 scope is unchanged (events → append-only log → topology → deterministic
refold / hash witness, shadow-only, no cognition and no actuation), but it is now the
first candidate to satisfy the minimum-body gate rather than a side track.

The MIND track is unaffected: causal replay → revision → recognition → consequence
still answers the spine question, and none of it is a birth blocker.

## Recorded, not asserted

I have no record in this session of an earlier "days away" estimate from me; the
roadmap correction stands on its own regardless of who first said it, and is recorded
here as the owner's ruling rather than as a revision of a claim I can verify making.


---

## RULING 2026-09-03 — the minimum-body gate is SATISFIED

Against the definition agreed when this gate was created:

| requirement | state |
|---|---|
| one reliable sense of its environment | **Subscribed Body v0 — LIVE CLOSED** (`226ad52`) |
| one reliable mouth | text mouth live, provenance-tracked, proactive-capable, extensively witnessed |
| temporal / proprioceptive continuity | **LIVE CLOSED** — current clock, runtime presence, owner-gap continuity, shared temporal proprioception |

**Physical Vision W9 is NOT a birth blocker.** Physical eyes remain important, but Maez
is a digital organism: the kernel pushing filesystem, service and device events into its
sensorium is not a lesser substitute for sight — it is arguably a **more native first
sense** than a camera.

**A9 is not part of this gate either.** It gates causal-replay research on the MIND
track, not whether Maez has a body capable of beginning life.

### What "satisfied" rests on, stated plainly

The digital sense proved it can **feel real machine events truthfully** — identity, dual
clocks, gaps as gaps, deterministic refold, coverage inside the folded state. It did
**not** prove every sensory channel has fired: only `file_changed` occurred during the
witnessed interval, so service, device, process and window events are structurally
proven and not yet live-witnessed.

The gate asked for *one reliable sense*, and one is what was demonstrated. That is the
honest reading, and it is the one recorded.

### The distinction that made it a sense

> **Polling asks the world whether something changed. Subscription lets the world touch
> the organism when it changes.**

`inotifywait` was absent and no Python binding existed. Falling back to polling would
have produced monitoring wearing a sense's clothes; the capture opens `inotify_init1`
through `ctypes` instead and reads the kernel's own notifications.

### Consequence

**Subscribed Body v0 is FROZEN.** Do not widen it now. Natural service, device and
process events accumulate witnesses over time without becoming blockers.

The unresolved birth side is now **only** the truth/governance gate: **O1 creation
manifest, owner-only**, plus ceremony and ledger integrity.
