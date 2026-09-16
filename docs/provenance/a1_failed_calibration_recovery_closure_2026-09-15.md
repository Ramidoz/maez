# A1 failed-calibration recovery: closure

Date: 2026-09-15

## Standing

`A1_FAILED_RECOVERY_COMPLETE / MAEZ_RESTORED / BODY_INTERVAL_ADOPTED_NOT_RESTARTED / FAILED_EVIDENCE_PRESERVED / NO_RETRY`

This closes the restoration only. The A1 calibration attempt remains permanently `FAILED` with
exactly 4 of 60 workers. It was never retried, never resumed and never published.

## Phase history

| phase | package | time | receipt | result |
|---|---|---|---|---|
| prepare-failed-restoration | R1 | 17:42 | failed-restoration-ready.json | PASS |
| restore-canonical | R1 | 18:19 | canonical-restored.json | PASS |
| restore-body | R1 | 18:29 | restore-body/failure.json | REFUSED |
| adopt-verified-live-body | R2 | 19:04 | live-body-adopted.json | PASS |
| restore-graphical | R2 | 19:11 | graphical-restored.json | PASS |
| verify-restored | R2 | 21:30 | restored-verified.json | PASS |

The R1 `restore-body` refusal is `BODY_LAUNCHED_PROCESS_CHANGED` with standing
`FAILED_STOP_NO_RETRY`. It stands as history. The body it started is healthy and was adopted on
independent evidence by R2, never restarted. The refusal was never converted into a pass, and
every R2 receipt carries it forward.

An earlier attempt at the final phase, at 21:11, never reached the controller. Sudo
authentication failed, so no phase directory and no receipt were created. The phase was
therefore unconsumed and the 21:30 run was a first run, not a retry.

## Receipt digests

```
R1/failed-restoration-ready.json   8498c30ac6e19352fae4b46afae7d034…
R1/canonical-restored.json         319cf28027db564dec6bd33cdf177d0d…
R1/organism-health.json            52d2f50c9f4a37885fe5498da0d49401…
R1/body-restart-claim.json         c3e180e63645bcf0dc29571ff0ce31d3…
R1/restore-body/failure.json       a58d52ed3274a4f1ae08f613607e7239…
R2/live-body-adopted.json          afd032a4ddfd0165855c585524fa7cce…
R2/graphical-restored.json         2c8ed07171d9a907accfd10eb9cb2403…
R2/restored-verified.json          7de6e2973199247458863233170f20a3…
```

## Restored state

Fifteen units, all active with the identities recorded across the restoration: twelve canonical,
the body, and two graphical. Primary inference serves `qwen38-27b`, the judge serves
`maez-judge`, the organism is alive, the web answers 200, and the protected configuration equals
the frozen Q0 snapshot.

The body interval is process 1804105, birth tick 42360858, invocation
`96e4ab14a2e44ee4bed4047a4f0a4f3f`, node `856ad8d4be823518edc434d462461db2`, boot
`eec65611-7fe3-40f4-b4de-b8d8d967011d`. One bus segment `bus_ab13de00ee21` and one segment per
channel, ten registry events, zero interruptions, gaps, losses and admissions, and the capped
process standing `FRESH_SEGMENT_CAPPED_NO_PROCESS_OUTPUT` at 536,870,912 bytes.

The environment adjudication `RECOVERY_EXPECTED_BINDING_STALE` holds after graphical restoration.
The live body still lacks all four session-context variables, its normalized digest is
`171d4f5a…`, and the reconstruction still reproduces the frozen expectation `883706a4…`.

## Preserved failed evidence

`native_status=FAILED` permanently. Publication and retry both forbidden. The 58-file attempt
inventory and 6-file custody set are byte-exact, seal `5a1554ee…`, archive `f2168951…` at
485,252,555 bytes, grant `bacf70e8…`.

## Related records

- `a1_failed_recovery_r1_body_binding_adjudication_2026-09-15`
- `maez_replicate_failed_latch_observation_2026-09-15`

## Open follow-up, not implemented

1. Refactor body-process identity so session-scoped graphical variables are represented
   separately from durable process identity.
2. Retain canonical pre-images, or an equivalent field-level representation, alongside frozen
   identity digests so a mismatch can be decomposed deterministically.
3. Record the query trail for read-only recovery phases, which currently leave an empty phase
   directory.

## Not authorized

A1 calibration retry, a new A1 grant, checkpoint inspector repair, scientific publication and
generic recovery all remain unauthorized.

Machine-readable form: `a1_failed_calibration_recovery_closure_2026-09-15.json`.
