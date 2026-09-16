# Q2 admission clean; full dwell rehearsed read-only

Date: 2026-09-16

## Standing

`S5_Q2_ADMISSION_CLEAN / Q2_AUTHORIZED / START_READY_NOT_AUTHORIZED /
CALIBRATION_NOT_AUTHORIZED`

Nothing was executed. No Q2 evidence exists.

## The accepted quiescence receipt

```
/tmp/graphical-quiescence.json
60192539249007a711eb8682b89fb660bbc1986be0fd17a6c53b2a09b6f24c9c
standing  A1_S5_GRAPHICAL_GPU_QUIESCENCE_VERIFIED
26 checks, 0 failures, run as root, q2 not entered, no evidence written
```

The digest matches what the owner reported, exactly.

## Admission

`bindings()` accepted, which covers the code manifest, the supervision and framing witnesses,
the grant digest, `controller.verify_grant` against the S5 package's computed bindings, and
the twelve-by-sixty census. `canonical-stopped.json` is present. `phase_admission('q2')` is
admitted. Consumed phases are still `q0` and `stop-canonical` with no failure receipt, and no
Q2 evidence exists. Epochs are unchanged since Q0. The grant is unexpired with 46.3 hours
left, far beyond one full worker timeout.

## The resource contract, evaluated as Q2 will

| gate | observed |
|---|---|
| GPU compute clients | 0 |
| all thirteen stopped units | inactive, dead, PID 0, no control group |
| calibration unit | inactive, dead, PID 0, no control group, zero restarts |
| calibration cgroup | absent |
| superseded r2 and r3 | inactive and failed, both with no process |
| disk free | 388.6 GiB against a 100 GiB floor |
| memory observable | 58.0 GiB available |
| research controller or worker | none |

`validate_resources` accepts this state. The writable-handle term is supplied from the root
quiescence receipt, because that scan needs root to see every process's descriptors and this
audit ran unprivileged.

## The dwell, rehearsed

A full sixty-second inotify watch over all 51 protected roots, read-only, using M1's own
watcher rather than a reimplementation. It is not the `q2` phase, entered nothing and wrote
nothing.

The watch stayed quiet for 60.1 seconds. The protected snapshot of 2,747 entries was
identical before and after. The OOM counter stayed at 0 and the memory pressure full counter
stayed at 41,926,489. GPU clients remained zero. Epochs remained unchanged.

That is the strongest available pre-evidence that the real dwell will survive: the phase
refuses on the first relevant filesystem event, and across a full-length rehearsal there was
none.

## What the phase itself enforces

`watch_interval` drains the watch, takes an entry snapshot and probe, validates the contract
against itself, then loops until the deadline re-probing and re-validating against the entry
observation every second, draining the watch each time. Any relevant event refuses
immediately with `PROTECTED_STATE_EVENT`. At the end it takes an exit probe and snapshot,
validates the entry and exit pair, and refuses unless the two snapshots are identical. The
OOM and PSI counters must be equal between entry and exit. Then the phase checks epochs and
writes `Q2.json`.

Expect it to take several minutes of wall clock, not sixty seconds. The dwell is a full
minute, each loop iteration re-probes seventeen units plus the GPU census plus a complete
descriptor scan, and each of the two protected snapshots covers 2,747 entries. Silence during
that time is the expected behaviour.

## Not authorized

start-ready, calibration start, workers, restoration.

Machine-readable form: `a1_s5_q2_authorized_2026-09-16.json`.
