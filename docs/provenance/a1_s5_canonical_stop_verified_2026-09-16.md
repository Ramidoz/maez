# Canonical stop verified; Maez is quiescent, the graphical stack is untouched

Date: 2026-09-16

## Standing

`A1_S5_CANONICAL_STOP_VERIFIED / GRAPHICAL_GPU_QUIESCENCE_NOT_YET_AUTHORIZED /
CALIBRATION_NOT_AUTHORIZED`

Phase standing PASS. No failure receipt anywhere. `q0` and `stop-canonical` are the only
consumed phases. 95 standing verification checks and 38 targeted checks, zero failures.

```
canonical-stopped.json   432015be5df36242ecbf6ed4adca2dfac5dd4264659159fd2fe893c750fe3c04
body-before-stop.json    167a318dce86ea709d3bfc5264f3ccf5b07870035c5369be40b95d7d7127ccdf
body-clean-closure.json  a236a42582d47b5d63680153ef204ffbd120f0de01a861c6ea74328a4cef3cb9
shutdown-boundary.json   6228b1676f68366c05749e1f39235a1a26c28194e7a883c77e94f80b9178fe81
```

## The stop

All thirteen units stopped, in the frozen seven-group order, with the body at position eleven
of thirteen, which is its unchanged index, and the two inference servers last. Each unit has
its own receipt recording a clean stop: inactive, dead, no main or control pid, no control
group, result success, and an exit of either zero or SIGTERM. Live state now agrees for all
thirteen, and no cgroup remains for any of them.

The phase issued exactly thirteen stop commands among 44 recorded commands, all returning
zero. No start, restart, enable, reset-failed, isolate or kill appears anywhere.

Both inference servers are inactive and dead with pid 0, no cgroup, and exit code 1 status 0.
The shutdown boundary receipt witnessed the single `llama-server` slot idle on the Q0 pid and
invocation, and records that no payloads were retained.

## The body

Pid 1804105 is gone. The service exited cleanly, code 1 status 0, result success. No body
writer process remains and no body cgroup remains. The closure is recorded as
`OWNER_AUTHORIZED_MAINTENANCE_NOT_REVIEW_FAILURE`, and the interval it closed is the accepted
one: pid 1804105, birth tick 42360858, invocation `96e4ab14a2e44ee4bed4047a4f0a4f3f`.

## Exactly the six witnessed segments closed

Each was witnessed before the phase ran, so this is a comparison against an independently
recorded set rather than against what the phase reported about itself.

| channel | segment | prefix bytes | appended |
|---|---|---|---|
| bus | `bus_ab13de00ee21` | 4,830 | 609 |
| dev | `seg_d92baa164354` | 2,217,012 | 892 |
| net | `seg_41c71ceb11ce` | 449,825,351 | 5,551 |
| proc | `seg_37d43c680773` | 536,869,915 | 869 |
| res | `seg_a94d9e85138a` | 6,596,117 | 923 |
| unit | `seg_2208f297de0e` | 24,781,295 | 977 |

Every prefix hashes to its pre-stop value, every appended region hashes to its recorded
digest, and every closure validates against the interval rules. Nothing was appended after
the closure. The appended records are six `intentional_disarm` closes, one bus segment close,
five sensor segment closes and two sensor records. Nothing else.

No gap, no loss, no bus interruption and no admission record was appended during the
shutdown.

## Historical segments stayed historical

The bus ledger holds five segments, of which four are now closed. One, `bus_294c3a8450ce`,
remains unresolved and was not selected as a closure target. It stays exactly as it was. The
closed set equals the witnessed set with nothing extra and nothing missing.

## Untouched, as required

The graphical stack is up and unchanged: `gdm.service` at pid 1862379 and
`gnome-remote-desktop.service` at pid 1862395, both active and running at their Q0
invocations. The calibration unit is inactive and dead with pid 0, zero restarts, no control
group and no cgroup. The attempt is still absent and custody still empty, and the grant and
its hash channel are unchanged.

The failed A1 evidence is byte-exact: seal `5a1554ee…` still FAILED, all 57 members exact,
58 attempt files, 6 custody files, original grant `bacf70e8…` unchanged.

The fresh replicate failure is preserved exactly: `maez-replicate.service` still failed and
failed under invocation `cb4a497e…`, exit status 3, zero restarts, exit timestamp still
2026-09-16 09:49:22 CDT. Its timer was stopped, as group one of the frozen order requires;
stopping the timer left the service's failed state untouched.

## Two instrument errors of mine, corrected in place

**A self-matching process scan.** My first pass reported no body writer process as a failure.
The process it matched was the shell running my own verification script, whose command line
contained the literal string it was searching for. The controller's real predicate, which
matches an argv element rather than a substring of the whole command line, passes. This is
the same class of error as an earlier broad command-line test in this programme.

**A verification process that crashed.** My second pass read whole sinks into memory,
including a 512 MiB proc channel and a 450 MiB net channel, and segfaulted under the
allocation pressure. It was rewritten to hash prefixes incrementally and read only the small
appended regions. Nothing about Maez was implicated; the instrument was at fault both times.

## A verifier section made stage-aware

The body section asserted a live interval, which stopped being the right claim the moment the
authorized stop ran. It now derives the stage from the consumed phases: before
`stop-canonical` the body must be the accepted live interval, after it the body must be
cleanly stopped at exit zero with its closure receipts and exactly the six witnessed segments
closed. The identity checked never changes; only the claim about its state does.
`authorized_through` advanced to `stop-canonical`.

The verifier moved from `6a37493f…` to
`7530b325b39a30ec26b090a6b36fbcd78f0783e3a25b983951286ae60a3677ae`. The three executing
packages are unchanged. Predecessors recorded, none rewritten.

## Still unauthorized

Graphical and GPU teardown, Q2, start-ready, calibration start, worker execution, recovery.

Machine-readable form: `a1_s5_canonical_stop_verified_2026-09-16.json`.
