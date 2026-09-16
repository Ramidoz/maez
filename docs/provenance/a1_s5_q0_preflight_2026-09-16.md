# Q0 preflight clean; Q0 authorized, nothing else

Date: 2026-09-16

## Standing

`S5_Q0_PREFLIGHT_CLEAN / Q0_AUTHORIZED / STOP_CANONICAL_NOT_AUTHORIZED /
CALIBRATION_NOT_AUTHORIZED`

90 certifying checks, 0 failures. No live action taken.

## Every required item, observed

| requirement | observed |
|---|---|
| S5 closure | `07758ac9…`, 72 members, zero drift |
| M1 code and package manifests | `d921cd35…` and `98373535…`, zero drift |
| installed calibration fragment | `23101731…`, root, 0644, identical to the S5 source |
| fresh grant | `ac188a7d…`, mode 0444 |
| independent grant-hash file | present, 0444, equals the grant digest |
| grant unexpired | expires 2026-09-18T17:23:25Z |
| access-begin receipt | `585337de3a56249948f95474779b0a83f16edc7ed05070788bac2ba40928b714` |
| access-confirm receipt | `7b1a0f5ea12bdfc7790ec4aac285ff6518c7791496c89d32e7311d43f8d47b6c` |
| maintenance phases consumed | none |
| maintenance failure receipts | none |
| fresh S5 attempt | absent |
| custody | exists, empty |
| calibration unit | loaded, static, inactive, dead, MainPID 0, NRestarts 0, no control group, no cgroup |
| r2 unit | inactive/dead |
| r3 unit | failed/failed, latch untouched |
| canonical services | all ten equal the pre-maintenance baseline |
| body | pid 1804105, birth tick 42360858, invocation `96e4ab14a2e44ee4bed4047a4f0a4f3f`, zero restarts |
| failed A1 attempt | seal still FAILED, 57 members, zero drift, 58 attempt files |
| supervision witness | seal `009b0387…`, archive `a58d401c…`, 112 members, loose and archived exact |
| framing witness | closure `1f566173…`, six checkpoints exact, inspector `894617dd…` |

## Preconditions Q0 itself enforces, checked ahead of time

The owner's list does not name these, but Q0 refuses on them, so they were checked rather
than discovered mid-phase.

All thirteen enumerated units are loaded and active. The three auxiliary jobs are quiet with
no process. Both graphical units are active and will be recorded in the Q0 snapshot. Both
model endpoints answer healthy, reporting `qwen38-27b` on 8080 and `maez-judge` on 8081. The
45 bound body source and configuration files, the interpreter, the repair commit ancestry,
the bus source digest, the source census and every bytecode cache all verify.

One part of `verify_body_sources` uses `runuser`, which only root may call, so it could not be
exercised unprivileged. It will run under sudo during Q0. Everything around it verifies now.

## A new observation, surfaced and not acted on

`maez-replicate.service` is in the failed state again, a fresh failure at 09:49:22 CDT today
under invocation `cb4a497e…` with exit status 3, triggered by its timer. The timer is active
and next fires 2026-09-17 00:08:38 CDT.

This is a new, independent failure, not the historical latch reappearing. The historical
failure under invocation `7925ebd5…` remains preserved and separate.

It does not block Q0. The predicate requires auxiliary jobs to be inactive or failed with no
process, and this satisfies it. Nothing was reset, started, stopped or cleared, consistent
with the standing ruling on this unit. The repeated status-3 failure looks worth a separate
look on its own terms, later, and is not folded into this cycle.

## What Q0 does and does not do

Q0 reads and records. It writes `Q0.json` and a phase directory. It starts nothing, stops
nothing, and issues no mutating command. It captures unit identities, the body interval and
channel snapshots, the protected configuration snapshot, epochs, the graphical units, the
auxiliary jobs, resource observations and the model identities.

## Seals

The three executing packages are unchanged at their accepted values. Only the verifier moved,
from `e331517083…` to `9480165b36ad805056ad1e724bfc5aa855fe9dd2555d077aad0b64c9548d0a68`, to
pin the two access receipts now that they exist. Predecessors recorded, none rewritten.

## Still unauthorized

stop-canonical, body stop, graphical shutdown, Q2, start-ready, calibration start, workers.

Machine-readable form: `a1_s5_q0_preflight_2026-09-16.json`.
