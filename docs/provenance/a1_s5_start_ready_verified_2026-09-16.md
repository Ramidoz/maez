# start-ready verified; the calibration start is the one remaining owner act

Date: 2026-09-16

## Standing

`A1_S5_START_READY_VERIFIED / CALIBRATION_AWAITING_FINAL_OWNER_AUTHORIZATION`

Phase standing PASS, no failure receipt, consumed phases `q0 → stop-canonical → q2 →
start-ready`. 95 standing verification checks and 34 targeted checks, zero failures.

```
start-ready.json  67db9bbc8f1c75acf9f7fd4afb36cb5a3d51b73d484b1634936a0237dd9322b9
```

## The receipt

Four fields and nothing else:

| field | value |
|---|---|
| `standing` | `PASS_START_SEPARATE_OWNER_COMMAND` |
| `Q2_sha256` | `49016a41…` |
| `grant_sha256` | `ac188a7d…` |
| `checked_monotonic_ns` | 777.3 seconds after the Q2 exit probe |

Each binding was checked against the file it names rather than read back. The recorded Q2
digest equals the live `Q2.json` and the accepted receipt. The recorded grant digest equals
the live grant, the accepted value, the independent hash channel and what Q0 recorded. Four
independent sources agree.

## The phase created nothing else

Twenty-one files in its directory: twenty command receipts and one standing file. The
commands are sixteen user-manager shows through `runuser`, three system-manager shows and one
GPU census query. All returned zero. No mutating verb appears. `start-ready.json` is the only
new top-level receipt, and the run directory's file list is otherwise unchanged.

## Protected state and epochs

The live protected snapshot still equals the Q2 exit snapshot, all 2,747 entries. Epochs
still equal Q0. The Q0 and Q2 receipts are unchanged at their accepted digests.

## Attempt, custody, calibration

The fresh S5 attempt is still absent. Custody is still empty. The calibration directory holds
exactly three entries: the grant, its hash and the empty custody directory.

The calibration unit is inactive and dead at PID 0 with zero restarts, no control group and no
cgroup, and it has never been activated: both its activation timestamps are empty.

## Everything else

All thirteen units still stopped, the body process still gone, zero GPU compute clients, both
superseded units in their preserved states, the failed A1 attempt byte-exact at 57 members,
and the grant unexpired with 46.0 hours remaining.

## What remains

One act. The readiness receipt says so in its own standing: `PASS_START_SEPARATE_OWNER_COMMAND`.
Readiness and the start were designed as two separate owner decisions, and only the first has
been taken.

The grant expires 2026-09-18T17:23:25Z. Sixty workers at a per-worker ceiling of thirty
minutes fit inside the remaining window with a wide margin, but the clock is running and the
window is not renewable without issuing a new grant.

## Verifier

`authorized_through` advanced from `q2` to `start-ready`. No predicate changed. The verifier
moved to `68ec05291eaf16adf0ad4271234032c03a1413012742df49a2d71f39e3185dab`. Predecessors
recorded, none rewritten.

## Still unauthorized

Calibration start, workers, finalize, restoration.

Machine-readable form: `a1_s5_start_ready_verified_2026-09-16.json`.
