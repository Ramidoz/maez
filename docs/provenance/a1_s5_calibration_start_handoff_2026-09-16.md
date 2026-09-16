# S5 calibration start handoff ready; not started

Date: 2026-09-16

## Standing

`A1_S5_CALIBRATION_START_HANDOFF_READY / OWNER_START_NOT_YET_AUTHORIZED`

37 read-only admission checks and 95 standing verification checks, zero failures after one
instrument error of mine was corrected. Nothing was started.

## Admission, against the installed unit and the S5 controller

| item | observed |
|---|---|
| grant | unexpired, 45.9 hours until 2026-09-18T17:23:25Z |
| grant digest vs independent hash channel | equal, `ac188a7d…` |
| attempt path | absent |
| custody | empty, no supervision claim |
| installed fragment | `23101731…`, identical to the S5 source |
| S5 closure | `07758ac9…`, all 72 members exact |
| supervision witness | exact |
| six-case framing witness | exact |
| `bindings()` with authority | accepted, including `verify_grant` and the census |
| model | 17,923,394,624 bytes, rehashed in full to `bee238bb…` |
| multi-token prediction | false in both census and configuration |
| census | 12 calibration, 24 comparison; grant census 12 and 60 |
| controller, wrapper, worker, model processes | none |
| GPU compute clients | zero |
| calibration cgroup | absent |
| calibration unit | inactive, dead, PID 0, no control group, zero restarts |
| ever activated | no; all three activation timestamps empty |
| unit contract | `Type=exec`, `Restart=no`, `RemainAfterExit=no` |
| Q0, Q2, start-ready receipts | all three exact |
| protected state since start-ready | no drift, 2,747 entries |
| epochs | still equal Q0 |

## My own error, again

My process scan first reported a controller or worker running. The match was pid 1905095,
`/bin/bash`, the shell running my own verification script, whose command line contained the
strings being searched for.

This is the second time in this cycle I have made that exact mistake, having flagged it
myself during the canonical-stop verification and then repeated it. Restated on the
executable rather than on a substring of the command line, and cross-checked against the
controller's own predicate from `probe()`, there is no controller, wrapper, worker,
`llama-server` or `llama-judge` process. The finding is clean; the instrument was not.

## The command

```
sudo systemctl start maez-native-continuity-a1-provenance-s5-calibration.service
```

Plain activation through the system manager, as the installed unit contract calls for.
Nothing added, no `--no-block`, no wrapper, no reconstruction.

M1 froze no calibration start procedure, just as it froze no graphical teardown procedure.
The frozen artefact is the unit contract itself. The `owner_start.sh` in the supervision
preparation package starts the four qualification units, not this one, and is not the source
here.

The command returns in seconds because the unit is `Type=exec` and systemd reports activation
once the main process has been executed. That is not completion.

## One start only, by four independent mechanisms

None of them added by this handoff.

1. `claim_attempt` creates the attempt directory exclusively and refuses with
   `ATTEMPT_EXISTS`, its own source calling controller restart and resume prohibited.
2. `supervision.claim` creates `custody/claim` exclusively and refuses with
   `SUPERVISION_ALREADY_CLAIMED`.
3. The unit is `Restart=no`.
4. The terminal recorder refuses to let a rejected second invocation overwrite or claim the
   prior attempt.

The grant carries `resume: false` and `retry: false`.

## Duration and window

Sixty workers, each loading a 17.9 GiB model. Expect hours. The per-worker ceiling is the
smaller of thirty minutes and the grant's remaining time, so the worst case is thirty hours
against 45.9 hours remaining. There is margin and the clock is running.

## While it runs

No interpretation. Liveness observation only: unit state, the raw attempt directory listing,
and the GPU compute census. Partial worker counts, partial logs and intermediate outputs will
not be read as results.

## On any refusal, nonzero result, partial launch or identity mismatch

Preserve the evidence, do not retry, do not start again, do not finalize, do not restore. A
failed calibration is a legitimate terminal outcome with a qualified route back, and that
route begins with sealing what happened.

## After a terminal state

Seal and independently verify the raw evidence first. Then finalize, then restoration, then
any scientific reading. Each is a separate authorization.

## Seals

The start handoff is documentation on no execution path, so M1's code manifest stays
`d921cd35…` with zero drift. The M1 inventory moved to `39ea6b99…` and the verifier to
`93f365e37bfafd85cf9422273b18eca0d563f410268729cedf709660b7521836`, with every prior
inventory kept in history.

Machine-readable form: `a1_s5_calibration_start_handoff_2026-09-16.json`.
