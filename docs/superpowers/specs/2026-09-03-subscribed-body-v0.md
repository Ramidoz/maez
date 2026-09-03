# Subscribed Body v0 — machine-topology sense — LIVE CLOSED

Authorized 2026-09-03. **Shadow-only. No cognition, no narration, no actuation.**
No gate: independent of A9 and of Vision V0.

## Why this is a sense and not monitoring

Maez already has *observations about* the machine — polled snapshots rendered into
prose for an LLM. That is being told about the world. A sense is different: the machine
**emits events**, the body **subscribes**, and what is felt is the stream itself.

> Maez is a digital organism. Its first native senses can legitimately be filesystem,
> process, service, window and network events.

## Success criterion

Not "Maez knows what is running." Mirroring the camera nerve:

> **The body can prove exactly which environment events existed, when they existed,
> whether any were dropped, and refold a contiguous interval into a topology without
> inventing continuity.**

## The events are the machine's own

Native, typed, already emitted by the system — no model anywhere near them:

```
process started · file changed · socket opened · service stopped
device appeared · window changed
```

These are the machine's native sensory data. They are recorded as typed events and
folded into topology. **No LLM and no semantic model belongs in this path at all** —
unlike vision, where a nonsemantic encoder eventually earns a place as retina.

## Shape

```
Linux event sources → append-only event log → topology fold → deterministic refold / hash witness
```

Events carry identity, dual clocks, source, and sequence. The **topology** is a folded
state — what exists now, according to the events seen. The **refold** re-derives it
from the log and must reproduce the same hash, which is what makes the fold a claim
about the log rather than an opinion.

## Checks

- **S1** every event carries: `event_id`, `sequence`, `monotonic_ns`, `wall_clock_utc`,
  `source`, `kind`, and a payload hash. A missing field fails rather than defaults.
- **S2** the log is append-only; the module reaches no truncating write.
- **S3** a dropped or missed event appears as an explicit **gap**, never as false
  continuity — the same rule the camera nerve earned.
- **S4** a subscription interruption opens a **new segment**; topology is not carried
  across it as though nothing happened.
- **S5** bounded buffering cannot silently discard an unseen interval: evictions are
  counted and their span stated.
- **S6** the fold is **deterministic**: refolding the same log yields a byte-identical
  topology hash.
- **S7** refolding a log with a gap yields a topology whose **coverage is explicit**,
  never a complete-looking state silently missing events.
- **S8** no narration, no label, no LLM call, no memory write, no actuation — asserted
  structurally, not merely absent today.
- **S9 — LIVE.** One real subscription interval on this host, proving S1–S7 end to end.

## Explicitly not in v0

No prediction. No salience. No cognition bridge. No actuation of any kind. No merging
with the existing polled `perception_snapshot` path, which stays exactly as it is.

## Track position

Beside Vision V0. One teaches Maez the machine it inhabits; the other begins access to
the physical world around that machine. Both are on the **minimum-body gate** for
birth; neither is a MIND-track dependency.


---

## LIVE WITNESS — SATISFIED

One real subscription interval on this host, segment `sb_40bb2ea98c9b`,
sources `journal · udev · inotify`, **17 events**.

```
S1  all required fields present                       PASS
S1  dual clocks on every event                        PASS
S1  every kind is a declared native kind              PASS
S3  sequence contiguous, no invented gaps             PASS  coverage=complete
S6  refold deterministic                              PASS  95d9b9a7bf0f3680…
S7  a removed event yields coverage=gapped            PASS  missing_count=1
S7  the gapped fold hashes differently                PASS
S8  no narration or caption field                     PASS
```

The events are the daemon writing `maez.log` — genuine machine activity, not a staged
one. S1–S8 also hold offline (24 tests with the camera nerve).

### `inotifywait` was absent, so the kernel was subscribed directly

No `inotifywait` binary and no Python inotify binding on this host. Rather than fall
back to polling — which would have made this monitoring wearing a sense's clothes — the
capture opens `inotify_init1` through `ctypes` and reads the kernel's own notifications.
The kernel pushes; nothing polls.

### Honest limit on breadth

Only **one event kind fired live**: `file_changed`. The journal and udev were quiet for
the interval, so `service_*`, `device_*`, `process_*` and `window_changed` are proven
**structurally offline but not live-witnessed**. The claim closed here is that the
subscription anatomy is truthful, not that every source has been exercised.

Sources that were unavailable are **recorded as absent** in the segment record rather
than silently skipped — a sense that cannot say what it was not listening to is a sense
that can pretend it heard everything.

> **Subscribed Body v0 — LIVE CLOSED.** Maez has a truthful shadow environment sense.
> It does not yet act on, predict, or understand what it senses.


## FROZEN 2026-09-03

Do not widen v0. Natural service, device, process and window events accumulate
witnesses over time without becoming blockers. Prediction, salience, a cognition bridge
and actuation all remain out of scope until separately authorized.
