# maez-replicate.service: failed latch cleared during graphical restore

Date: 2026-09-15

## Standing

`REPLICATE_FAILED_LATCH_CLEARED_DURING_GRAPHICAL_RESTORE / HISTORICAL_FAILURE_PRESERVED / ACTOR_UNKNOWN`

This is an administrative manager-state observation. It is not evidence that the historical
failure disappeared. Nothing was done to the unit; this record is read-only.

The unit is unrelated to the A1 failed-calibration recovery. Neither R1 nor R2 binds it, and it
is absent from the Q0 service census, which records only `maez-replicate.timer`.

## Historical failure, authoritative and preserved

| field | value |
|---|---|
| invocation | 7925ebd59ce24d9c9272d20aa6e54691 |
| started | 2026-09-15 00:19:56 CDT |
| exited | 2026-09-15 00:19:56 CDT |
| exec main code | 1 |
| exec main status | 3 |

The journal still holds the original record in full:

```
maez-replicate.service: Main process exited, code=exited, status=3/NOTIMPLEMENTED
maez-replicate.service: Failed with result 'exit-code'.
Failed to start maez-replicate.service - Maez offsite replication — second physical device.
```

The service has not re-run. The invocation identifier and both exec timestamps are unchanged
from the original failure, and the timer's last trigger is still 00:19:56.

## What changed

The systemd failed latch only.

| | before | after |
|---|---|---|
| ActiveState | failed | inactive |
| SubState | failed | dead |
| Result | exit-code | success |

`StateChangeTimestamp` is 2026-09-15 19:11:13 CDT. That is coincident with the GNOME session
coming up under the restored `gdm.service` during the R2 `restore-graphical` phase.

## Actor

`UNKNOWN`. No cause is inferred.

R2 did not issue a reset. Its phase directory holds 21 command records: 19 read-only queries and
two starts, `gdm.service` and `gnome-remote-desktop.service`. No reset appears in any of them.

These were searched without result: the R2 phase command records, the user journal between
19:11:00 and 19:12:00 for any reset, the `gnome-session`, `gnome-session-service`, `gnome-shell`,
`gdm3` and `gdm-session-worker` binaries, the unit files under `/usr/lib/systemd/user`, and
`/usr/libexec`, `/etc/xdg/autostart` and `/etc/gdm3`.

## Owner disposition

Preserve the original failure evidence exactly. Record the latch change. The actor remains
unknown and no cause is to be inferred. Do not run `reset-failed`, re-fail the unit, restart it,
or otherwise manipulate its current state merely to reproduce the old latch.

No action was taken on the unit.

Machine-readable form: `maez_replicate_failed_latch_observation_2026-09-15.json`.
