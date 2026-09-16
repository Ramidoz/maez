# stop-canonical admission clean; pre-stop body segments witnessed

Date: 2026-09-16

## Standing

`S5_STOP_CANONICAL_ADMISSION_CLEAN / STOP_CANONICAL_AUTHORIZED /
GRAPHICAL_GPU_QUIESCENCE_NOT_AUTHORIZED / CALIBRATION_NOT_AUTHORIZED`

Every admission item verified read-only immediately before the phase. Nothing was stopped.

## Admission

Q0 receipt `5d388a10…` is the accepted one and its standing is PASS. No maintenance failure
receipt exists and `q0` is the only consumed phase. The grant digest is unchanged, the
independent hash channel agrees, and 47.0 hours remain before expiry.

All thirteen Q0-recorded unit identities still equal live state, with no drift in pid, birth
tick, invocation, process image, argv digest, environment digest or fragment hashes. The body
is pid 1804105, birth tick 42360858, invocation `96e4ab14a2e44ee4bed4047a4f0a4f3f`, zero
restarts, active and running. The 42-file body code census is unchanged since Q0.

The calibration unit is inactive and dead with no process. The attempt is absent and custody
is empty. The r2 unit is inactive and dead, the r3 unit failed and failed.

## Preconditions the phase itself enforces

All thirteen units were active at Q0, so all thirteen will be stopped. The single
`llama-server` slot is idle, which the phase requires before it will stop that unit. Each of
the six body channels holds exactly one active segment, which the body capture requires.

## The body segments that must close, and only these

Witnessed before the phase, so closure can be checked against an independently recorded set
rather than against whatever the phase reports.

| channel | Q0-current segment |
|---|---|
| bus | `bus_ab13de00ee21` |
| dev | `seg_d92baa164354` |
| net | `seg_41c71ceb11ce` |
| proc | `seg_37d43c680773` |
| res | `seg_a94d9e85138a` |
| unit | `seg_2208f297de0e` |

Exactly these six must close with `intentional_disarm`. Historical unresolved segments stay
historical and are not closure targets. The interval-selection rules decide membership, not
recency.

## The frozen stop order

Seven groups, executed in this order, all through the user manager:

1. `maez-watchdog`, `maez-slice-a-checker`, `maez-backup.timer`, `maez-backup-drill.timer`, `maez-replicate.timer`
2. `maez-web`
3. `maez`
4. `maez-subscription-proxy`, `maez-searxng`, `minicheck-verifier`
5. `maez-body-shadow` (the body, at its unchanged frozen index, group five of seven)
6. `llama-judge`
7. `llama-server`

Both inference servers are stopped, and they are stopped last. The phase does not touch
`gdm.service` or `gnome-remote-desktop.service`; the graphical stack remains up and its
teardown is a separate, still unauthorized step.

## The replicate failure stays exactly as it is

`maez-replicate.service` is failed and failed under invocation `cb4a497e…` with exit status 3
from 2026-09-16 09:49:22 CDT. It is not a stop target. It appears only in the auxiliary
observation set, which the phase reads and never mutates.

`maez-replicate.timer` is a different unit and is a stop target in group one. Stopping the
timer does not touch the service's failed state.

Nothing resets it, restarts it, merges it with the historical latch, or investigates it. It
is preserved as a separate open engineering item for after A1.

## Stopping on refusal

Any refusal or partial failure writes `failure.json` and consumes the phase. There is no
retry and no generic recovery from this handoff.

Machine-readable form: `a1_s5_stop_canonical_authorized_2026-09-16.json`.
