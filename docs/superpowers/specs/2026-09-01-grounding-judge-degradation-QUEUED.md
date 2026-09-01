# Grounding judge — degradation recorded, cause UNKNOWN, QUEUED

**Read-only finding, 2026-09-01. Nothing changed.** Not to be actioned while the
authorship and proactive-ancestry witnesses are pending.

## Status

| dimension | state |
|---|---|
| process health | **HEALTHY** — pid 5466, up since 2026-08-25, `/health` HTTP 200 in ~21 ms (×3) |
| inference availability | **DEGRADED / INTERMITTENT in the current operating regime** |
| failure mode | **TIMEOUT** (`error_class=timeout`), every observed failure |
| breaker activation | **NOT OBSERVED** — zero `circuit_open` events |
| root cause | **UNKNOWN** |

Wording matters: *degraded in the current operating regime*, not "failing right
now." The 23:07:05 timeout is strong recent evidence, but the next request may
well succeed — the 22:24:37 proactive call did.

## Measured, 2026-08-31

| surface | unavailable | succeeded | success rate |
|---|---|---|---|
| telegram_surface | 28 | 52 | 65% |
| daemon_proactive | 20 | 44 | 69% |
| daemon_cycle | 18 | 10 | **36%** |
| dream_state | 4 | 8 | 67% |
| **total** | **70** | **114** | **62%** |

**A ~38% failure rate is functional degradation, not noise.**

The 17 log hits for "breaker" are Maez's own words in replies written during the
judge investigation — Maez discussing breakers, not breaker events. No breaker
opened.

## What is NOT concluded

The judge runs `--n-gpu-layers 0` (CPU-only Qwen3.5-4B) against
`MAEZ_JUDGE_TIMEOUT_S` defaulting to **5 s**, sharing the machine with the
primary brain. The `daemon_cycle` rate of 36% is suggestive. **This is
correlation only.** `/health` latency says nothing about completion latency, and
no completion probe was issued — a synthetic one would compete for the same CPU
and perturb the thing being measured.

*Possible mechanism is not what happened.* That is the error this lineage
already taught once about this exact organ.

## The consequence that must stay explicit

> **A judge timeout does not mean "grounding protection failed." It means that
> particular self-claim grounding path was absent for that event.**

Other independent mechanisms still act. On the 22:19 Thai turn the self-claim
auditor was disabled by timeout while the support gate's citation verifier
rewrote the reply seven times. Aggregate behaviour can look guarded while one
organ is unavailable nearly 40% of the time — and the visible symptom came from
the mechanism that was *working*.

## Queued instrument, for its own later lineage

Passive timing telemetry on **naturally occurring** judge requests — never
synthetic probes:

- request start/end monotonic time
- outcome: success / timeout
- surface
- prompt size
- generation settings
- enough concurrent-runtime state to test whether failures correlate with
  primary-brain or cycle load

That can distinguish "5 s is intrinsically too short" from "the judge queues
behind something" from "a different bottleneck" — without perturbing the box to
measure it.

## Why this waits

Live authorship and proactive-ancestry seams are awaiting witnesses, and judge
timing is one of the mechanisms those witnesses pass through. Changing it now
would alter a variable mid-experiment.
