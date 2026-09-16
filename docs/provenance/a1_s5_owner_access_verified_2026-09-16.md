# Owner access proof complete; Q0 still unauthorized

Date: 2026-09-16

## Standing

`A1_S5_OWNER_ACCESS_VERIFIED / Q0_NOT_AUTHORIZED / CALIBRATION_NOT_AUTHORIZED`

87 certifying checks, 0 failures. No maintenance phase has been consumed and no phase
failure is recorded.

## What the two phases established

| | access-begin | access-confirm |
|---|---|---|
| session leader | 1738444 | 1894023 |
| terminal | pseudo-terminal | pseudo-terminal |
| remote | yes | yes |

The second session is a different session leader, the first leader no longer exists, and the
nonce matched. The receipt records `RECONNECTED_BEFORE_GUI_SHUTDOWN`.

Both sessions report the same pseudo-terminal name, which is expected and is not a defect.
Pseudo-terminal numbers are reused. The discriminator is the session leader, and those differ
with the earlier one gone.

This is the claim that matters: the owner can reach this machine from a session that does not
depend on the graphical stack, and can do so again after the first such session is gone. The
cycle later removes the desktop, and that is the moment this proof is for.

## A disclosure to record, not to repair

The access nonce was pasted into the assistant channel in the terminal transcript. It is
recorded here because surfacing it is the honest thing to do, not because it can be undone.

Its protective value was already spent. The nonce is single-use and was consumed by
`access-confirm`, which refuses a second time because its receipt is written exclusively. A
replay is not possible. The nonce also lives, by design, in `access-begin.json`, which is
durable evidence and is not rewritten.

Nothing is being altered or cleaned up in response. Standing practice continues: the nonce is
never echoed in any summary, and the verifier reads the receipt without reading the value.

## A stage predicate corrected

The verifier asserted "maintenance run not started" by the absence of the run directory.
`access-begin` legitimately creates that directory, so the assertion became false the moment
the authorized phase ran.

Unlike the terminal predicate adjudicated earlier, this one had a real claim underneath it.
The claim is that no maintenance work has begun, and it is now stated directly: no phase
directory has been consumed, and no phase failure is recorded. That predicate holds across
the access phases and stays meaningful until Q0.

## State unchanged

The S5 closure, both M1 manifests, calibration staging, grant preparation, the grant and its
hash file, and the installed fragment are all at their accepted values. The calibration unit
is loaded, static, inactive and dead with no process and no cgroup. The attempt is absent and
custody is empty. All ten canonical services and the body interval are unchanged: pid
1804105, birth tick 42360858, zero restarts. The r2 unit is inactive and dead, the r3 latch
untouched, and the failed A1 attempt byte-exact.

Only the verifier moved, from `1deddb32…` to
`e331517083baacff215ec035d5463c014dedc47ad118aa32fb62d89921d32da0`. Predecessors recorded,
none rewritten.

## Still unauthorized

Q0, stop-canonical, graphical shutdown, Q2, start-ready, calibration start, worker execution.

Machine-readable form: `a1_s5_owner_access_verified_2026-09-16.json`.
