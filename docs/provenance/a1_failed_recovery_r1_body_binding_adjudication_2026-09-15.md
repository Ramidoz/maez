# A1 failed-recovery R1: body-launch binding adjudication

Date: 2026-09-15

## Standing

`VALIDATOR_REFUSED / BODY_LAUNCH_INDEPENDENTLY_ACCEPTED / R1_REFUSAL_PRESERVED`

Classification: `RECOVERY_EXPECTED_BINDING_STALE`

The R1 `restore-body` phase refused. That refusal is history and stays history. It is not
rewritten, not deleted and not converted into a pass. This document records why the refusal
was correct as written and why the body launch it refused is nevertheless accepted on
independent live evidence.

## The refusal

R1 phase `restore-body` raised `RuntimeError: BODY_LAUNCHED_PROCESS_CHANGED` at
`recovery.py:493`, comparing `r3.body_process_binding(now) == base["body_process_binding"]`.
The phase receipt at `restore-body/failure.json` carries standing `FAILED_STOP_NO_RETRY`.
The exclusive `body-restart-claim.json` was already written, so the phase cannot run again.

The exception was raised after the body had started and before any segment validation ran.

## What actually differed

Three of the four binding fields are byte-identical. Only the environment digest differs.

| field | expected (Q0) | observed |
|---|---|---|
| exe | /usr/bin/python3.14 | identical |
| exe_sha256 | 52e0a13e… | identical |
| argv_sha256 | 0cbad8b8… | identical |
| environment_sha256 | 883706a429a93e17b67b7afb112c17ceb1e1918e35685ee8c62d36396339de3b | 171d4f5a9e2eff0bc4e6aefc3319c048424d9e75068483b68aac0d1129db1626 |

## Reconstruction

Q0 froze the digest without its pre-image, so the difference could not be decomposed from
stored evidence alone. It was reconstructed from processes that survived the teardown.

Adding exactly four variables to the live body's normalized environment reproduces the frozen
expectation byte for byte:

```
DISPLAY=:0
WAYLAND_DISPLAY=wayland-0
XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.90PMV3
GNOME_SETUP_DISPLAY=unix:/tmp/.X11-unix/X1
```

`sha256(json.dumps(live_normalized | these_four, sort_keys=True))` equals `883706a4…`. No
other subset of the candidate session variables reproduces it. The pre-image values were read
from process 3409, a `dconf.service` process running since 10 September, which predates the
teardown.

## Cause

The systemd user manager, process 2660, has run since 2026-09-10 20:49:38 and has not
restarted. Its exported environment block lost those four variables when the GNOME session was
torn down during authorized owner maintenance at 2026-09-15 16:04:39. The journal records the
session manager stopping and the graphical session target stopping at that moment.

The ordering is decisive. Q0 was frozen at 15:34, while the graphical session was up and the
previous body process had inherited the variables. The teardown followed at 16:04. Canonical
restoration ran at 18:19 and the body launched at 18:29, both after the variables were gone.

A census of the surviving user-manager children confirms the mechanism on this host.

| cohort | with the graphical variables | without |
|---|---|---|
| started before the teardown | 13 | 5 |
| started after the teardown | 0 | 16 |

The five pre-teardown processes without them are the early session daemons that started before
the GNOME session itself.

## Why reordering could not have satisfied the predicate

The frozen R1 handoff restores graphical access last, after the body, so the variables cannot
be present at body-restore time. Restoring graphical first would not help either, because the
`XAUTHORITY` path carries a per-session random suffix that a newly started session regenerates.
The predicate pinned session-scoped, partly random state into a cross-restart process-identity
check.

## Probe stability

Five consecutive reads of the live process returned one environment digest and one argv digest.
`BODY_PROCESS_BINDING_PROBE_UNSTABLE` is excluded. `ACTUAL_BODY_PROCESS_BINDING_MISMATCH` is
excluded because the executable, its hash and the argument vector are identical.

## Independent body predicate audit

The live interval is unit `maez-body-shadow.service`, process 1804105, birth tick 42360858,
invocation `96e4ab14a2e44ee4bed4047a4f0a4f3f`, started 2026-09-15 18:29:40, zero restarts.

- One fresh bus segment `bus_ab13de00ee21`, open reason start, coverage complete.
- One fresh segment per channel: `seg_37d43c680773` process, `seg_41c71ceb11ce` network,
  `seg_fac61ca8273c` unit, `seg_a94d9e85138a` resource, `seg_d92baa164354` device. None reused.
- Zero bus interruptions, zero gaps, zero losses, zero duplicate segments.
- Ten registry events, five registered and five armed, all under shadow provenance.
- Process channel at its cap: fresh segment, one `retention.cap@1` at 536,870,912 bytes, zero
  snapshots and zero deltas.
- Zero `consumer.use@1` and zero cognition admission. All appended ledger rows stand as
  `MECHANICAL`.
- All thirteen historical prefixes byte-identical; every sink grew by append only.
- Forty-five bound body source files, interpreter and unit properties all exact. Repairs
  `d0e21fe` and `e408108` are ancestors of HEAD and present in the running bus source.

Canonical state is unchanged: twelve units active with their restore-phase identities, primary
model `qwen38-27b`, judge `maez-judge`, organism alive, web 200, configuration equal to Q0.
The sealed FAILED A1 attempt, its archive, seal and receipts remain byte-exact, with publication
and retry still forbidden.

## Consequences

R2 adopts this live interval rather than starting one. See
`research/native_continuity_a1_failed_calibration_recovery_r2_2026_09_15`.

Two hardening items are accepted as follow-up work after full restoration and are deliberately
not implemented here. First, body-process identity should represent session-scoped graphical
variables separately from durable process identity. Second, future frozen identity digests
should retain canonical pre-images or an equivalent field-level representation, so a mismatch
can be decomposed deterministically instead of reconstructed from whichever processes happen to
survive.

Machine-readable form: `a1_failed_recovery_r1_body_binding_adjudication_2026-09-15.json`.
