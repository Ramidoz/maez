# Fresh S5 grant issued; maintenance not started

Date: 2026-09-16

## Standing

`A1_S5_FRESH_GRANT_ISSUED / M1_MAINTENANCE_NOT_STARTED / CALIBRATION_NOT_AUTHORIZED`

77 read-only verification checks, 0 failures. 218 offline tests pass across three packages.

## The grant

```
path            research/native_continuity_a1_provenance_s5_calibration_01/owner_grant.json
sha256          ac188a7d05a9854a4c33ef577de4354b614b92cd31d8784357514738a0161f06
issued          2026-09-16T17:23:25+00:00
expires         2026-09-18T17:23:25+00:00   (48 hours, not shortened)
mode            calibration
nonce           45e0e1226ace5f1018c253940369020b8fc278f474296ff6cd22edd6e321ca2a
device          GPU-2165a20b-6a83-a426-6223-d27881f463ce
census          12 fixtures, 60 processes
resume          false
retry           false
file mode       0444
```

The nonce is the supervision attachment's required attempt nonce, not a freshly generated
one. The grant carries the nine frozen bindings, including closure
`07758ac9…` and attachment `24998099…`.

```
attempt   research/native_continuity_a1_provenance_s5_calibration_01/attempt   ABSENT
custody   research/native_continuity_a1_provenance_s5_calibration_01/custody   EXISTS, EMPTY
```

The custody directory was created because the maintenance controller requires it to exist and
be empty at Q0 and the supervision wrapper writes its claim there at launch. Nothing else was
created. The calibration directory holds exactly two entries: the grant and empty custody.

## The independent grant-hash file was deliberately not written

`owner_grant.sha256` does not exist. The supervision wrapper reads it at launch and refuses
unless it equals the grant's own digest, so writing both from one act would collapse two
independent channels into one. The owner writes it, and passes the same value as
`--grant-sha256` on every maintenance phase. Three channels, three acts.

## Admission verified against the real code

The S5 controller's own `verify_grant` accepts this grant against the package's computed
bindings and the resolved attempt path. The resource authorization, the supervision authority
fields, the attachment digest and the nonce equality all pass. The offline checker reports
`GRANT_INPUTS_VALID_NOT_ISSUED` and the maintenance census predicate holds.

## Proofs after issuance

| claim | observed |
|---|---|
| attempt still absent | true |
| custody exists and is empty | true |
| calibration unit | loaded, static, inactive, dead, MainPID 0, NRestarts 0, no control group, no cgroup directory |
| installed fragment | `2310173141e83481ddbe9f893468e21e298236018006737032d9a8863b45a44a`, root, 0644 |
| canonical Maez | all ten baselined services unchanged in pid, birth tick and invocation |
| body interval | pid 1804105, birth tick 42360858, invocation `96e4ab14a2e44ee4bed4047a4f0a4f3f`, zero restarts, active and running |
| r2 unit | inactive/dead, no process |
| r3 unit | failed/failed, historical latch untouched |
| failed A1 attempt | seal still FAILED, 57 members, zero drift, 58 attempt files |
| maintenance run | not started |

## Expiry consequences, stated rather than assumed

No maximum expiry exists in the schema or the attachment, so 48 hours stands unshortened.
Three phases verify the grant as live authority: `q0`, `q2` and `start-ready`. Each worker
spawn takes its timeout as the smaller of 1800 seconds and the time remaining.

Restoration does not depend on the grant remaining valid. `finalize`, `restore`,
`restore-body`, `restore-graphical` and `verify-restored` require the grant file to still
match its digest, not to be unexpired. An expiry mid-cycle cannot strand the body.

## Three seals superseded, none rewritten

| package | prior | current | why |
|---|---|---|---|
| maintenance M1 | `e63cf187…` | `983735351f759fa454cf68d9dcd9f35c829dea801da67ea9415410ba3258cfec` | added the access handoff; code manifest unchanged at `d921cd35…`, zero drifted members |
| calibration-unit staging | `0c598932…` | `941a38dc1a079149251f14162aff029ea7ef943e2f5886a74643b238e2a00d80` | migrated four stage-specific tests; all three executables unchanged |
| grant preparation | `ad6e6f5f…` | `126211850eae0674284753c0983ac19ade403d6f9708cffb43a873505760fc1e` | added the issuance tool, receipt and seven tests; `grant_inputs.py` and the template unchanged |
| seal verification | `d975ef45…` | `ae17852d4d8c2635c7857de3db967a5d22e47f3f99e5b716afe23181bbad2843` | extended from the pre-install stage to the current one |

Every prior seal is preserved in its own manifest's supersession chain. None was rewritten.

## Stage-specific assertions that became historically false

Installation and issuance made several pre-install assertions untrue. They were migrated with
their reasons recorded, never deleted and never weakened: the unit is now asserted installed,
loaded, static and never started; the pre-install gate is now asserted to refuse correctly
with `GRANT_ALREADY_EXISTS`; the template is asserted not to be the grant; and the inspector
is recorded as having served its one stage, with its accepted receipt
`4ceb91215aa829b12d2b18fe658e07b6d078ce05d4b62e40ab4556357394ceaa`. Standing verification
from here is `verify_seals.py`.

## Next, unexecuted

`OWNER_HANDOFF_ACCESS.md` in the maintenance package covers the independent grant-hash file,
a freshness re-check, and the two access phases. Q0 is not authorized by it.

Machine-readable form: `a1_s5_fresh_grant_issued_2026-09-16.json`.
