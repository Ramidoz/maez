# S5 calibration reached a terminal FAILED state; raw evidence sealed

Date: 2026-09-16

## Standing

`A1_S5_CALIBRATION_TERMINAL_FAILED / RAW_EVIDENCE_INDEPENDENTLY_SEALED / NOT_FINALIZED /
NOT_RESTORED / NOT_INTERPRETED / NO_RETRY`

The calibration started once, ran for two minutes thirty-three seconds, and stopped. Nothing
has been finalized, restored, retried or interpreted.

## The start was clean and singular

```
started    2026-09-16 14:33:57 CDT
invocation 3646d4655ceb4a01beb5d1197fd596ce
controller pid 1905388
NRestarts  0
```

The custody claim binds what was accepted: the attachment attempt path, the attachment's own
attempt nonce, attachment digest `24998099…`, grant digest `ac188a7d…`, the system manager,
and the unit invocation. One attempt directory, one custody claim, one invocation, zero
restarts. The controller was admitted and entered.

## The terminal state

```
ActiveState   failed
SubState      failed
Result        exit-code
ExecMainCode  1
ExecMainStatus 1
exited        2026-09-16 14:36:30 CDT
MainPID       0
ControlGroup  empty, and the cgroup directory is gone
```

The supervision terminal record classifies it `NONZERO_CONTROLLER_EXIT`, with
`claimed_this_invocation`, `controller_admitted` and `controller_entered` all true, and
`restart` and `resume` both false.

## Operational cause, stated as operational

A worker process terminated on signal 11. `spawn_recorded` refused with `PROCESS_EXIT: -11`
and the controller exited 1.

| item | value |
|---|---|
| launches | 18 of 60 |
| exits recorded | 18 |
| unreaped | 0 |
| return code 0 | 17 |
| return code -11 | 1 |
| the one that segfaulted | `cal0-2048-31-repeat2` |

This is process-level accounting from launch and exit receipts. No worker output was read,
and none of it is a scientific result. Why a worker segfaulted is an open question and is not
answered here.

## The seal

The controller wrote its own `SEAL.json` with status FAILED over 252 members, and the S5
package's own `verify_seal` accepts it. Every file under `raw/` is sealed and no raw file is
missing from the seal. The attempt directory holds exactly those 252 files plus `SEAL.json`.

An independent seal was then taken, before anything else, in
`research/native_continuity_a1_s5_calibration_failure_seal_2026_09_16`:

```
INDEPENDENT_SEAL.json          3342a67d96c1e9d975acf4fb31ba6680c7e698ddd0736416d8abca8f148414ef
failed-calibration-raw.tar.gz  e00f6c998fd53603eec6aa791d7b45b5e78544215fdd5e5a000775d0c90fb244
```

It records a per-file digest and size for all 253 attempt files and all 6 custody files, the
controller seal's digest and status, the unit's terminal properties, the grant and its hash
channel, and the operational census. The archive is 2,772 MiB and every member in it was
verified byte-for-byte against the live file it came from, with zero drift.

Preservation no longer depends on the live tree.

## Live state

Everything remains quiescent. All thirteen canonical units inactive and dead, the body
process still gone, the graphical stack still down, zero GPU compute clients, and no
calibration cgroup.

The grant is unchanged and unexpired with 45.7 hours remaining.

## What this is, and is not

This is the FAILED terminal outcome that M1 was extended to handle. The route back to a
living body exists and is qualified: `finalize` types the outcome as
`CALIBRATION_FAILED_EVIDENCE_SEALED` under the same census, reaping, archive-hash,
protected-state and residue checks the complete route uses, records no scientific result, and
then restore, restore-body, restore-graphical and verify-restored follow.

None of that has been run. Each is a separate authorization.

It is not a continuity result, not a negative result, and not evidence about restoration
behaviour. Seventeen workers exited zero and one did not; nothing has been compared, scored or
read.

## Not done

Finalize, restore, restore-body, restore-graphical, retry, second start, and any reading of
worker output.

Machine-readable form: `a1_s5_calibration_failed_sealed_2026-09-16.json`.
