# start-ready admission clean

Date: 2026-09-16

## Standing

`S5_START_READY_ADMISSION_CLEAN / START_READY_AUTHORIZED / CALIBRATION_NOT_AUTHORIZED`

33 read-only checks, zero failures. Nothing executed.

## Phase history

| phase | standing | receipt |
|---|---|---|
| q0 | PASS | `5d388a10…` |
| stop-canonical | PASS | `canonical-stopped.json`, plus both body closure receipts |
| q2 | PASS | `49016a41…`, the accepted one |

Consumed phases are exactly `q0 → stop-canonical → q2`, in order, with no failure receipt
anywhere.

## Bindings

`bindings()` accepted with authority, covering the closure, both witnesses,
`controller.verify_grant` and the census. The S5 closure is `07758ac9…` with all 72 members
exact. The supervision witness verifies across its four files and the framing witness across
its closure and inspector. The installed calibration fragment is `23101731…`. The grant is
`ac188a7d…`, its independent hash channel agrees, and 46.1 hours remain.

## The four predicates start-ready evaluates

1. The attempt is absent and custody is empty.
2. The independent grant-hash file matches the grant digest.
3. The live protected snapshot equals the Q2 exit snapshot, all 2,747 entries.
4. Epochs equal Q0.

All four hold now.

## Resource gates

Zero GPU compute clients. No research controller or worker process. All thirteen units
inactive, dead, PID 0, no control group. The calibration unit inactive and dead at PID 0 with
zero restarts and no cgroup. Both superseded units in their preserved states, r2 inactive and
dead, r3 failed and failed.

The protected writable-handle gate is root-scanned and was recorded as zero at both Q2
probes, in the accepted receipt. `start-ready` re-runs it under sudo.

## What the phase does, read from its source

`start_ready` contains exactly one `durable()` call, writing `start-ready.json`. It contains
no `mkdir`, so it cannot create the attempt, and no start or stop verb, so it cannot touch
the calibration service. Its only subprocess activity comes from `probe()` and `bindings()`,
which issue the same read-only `systemctl show`, `nvidia-smi` and descriptor-scan calls Q2
used.

The receipt it writes records the Q2 digest, the grant digest, a monotonic timestamp and the
standing `PASS_START_SEPARATE_OWNER_COMMAND`. The name is literal: readiness and the start
are two separate owner acts, and this phase performs only the first.

## Not authorized

Calibration start, workers, finalize, restoration.

Machine-readable form: `a1_s5_start_ready_authorized_2026-09-16.json`.
