# FAILED finalize admission clean; one requested binding the frozen code cannot make

Date: 2026-09-16

## Standing

`S5_FINALIZE_FAILED_ADMISSION_CLEAN / FINALIZE_AUTHORIZED / RESTORE_NOT_AUTHORIZED`

27 read-only checks, zero failures. Nothing executed.

## Every predicate finalize applies

| predicate | observed |
|---|---|
| phase admission | admitted, `start-ready.json` present, no failure receipt |
| consumed phases | exactly q0, stop-canonical, q2, start-ready |
| `bindings(False)` | accepted |
| calibration terminal | `failed`, MainPID 0, no control group, no cgroup |
| seal, by the package's own verifier | accepted, status FAILED, 252 members |
| launches | 18, at or under the ceiling of 60 |
| the sixty requirement | applies only to COMPLETE, so it is skipped |
| reaping | 18 of 18 reaped |
| archive destination | absent, so the exclusive create succeeds |
| disk | 382.9 GiB free for an archive of about 2.8 GiB |
| members to archive | all 252 present, plus 6 custody files |
| GPU clients | zero |
| controller or worker processes | none |
| calibration cgroup | absent |
| protected snapshot | still equals the Q2 exit snapshot, 2,747 entries |
| epochs | still equal Q0 |
| Q0, Q2, start-ready receipts | all three exact |

The independent seal and archive are unchanged at their accepted digests, and all 253 attempt
files and 6 custody files are still byte-exact against that inventory.

## What finalize will write

Two receipts and one archive, and nothing else. It contains no start, stop or restore call.

```
native_status      FAILED                              (retained verbatim from the seal)
terminal_outcome   CALIBRATION_FAILED_EVIDENCE_SEALED
scientific_result  false
protected_equality true
native_seal_sha256 3403f7241220febe8589218fd0d750ea553ef0e4e0dc2cebca5c9c35e3d67075
archive_sha256     computed over the archive it creates
```

The 18 of 60 census is retained implicitly and exactly: finalize archives the raw tree as it
stands and records no count of its own, so nothing rounds the census up or reinterprets it.

## One requested binding the frozen controller cannot make

You asked finalize to bind the independent archive and seal. It does not, and I am not going
to make it.

The frozen `finalize` binds two things: the digest of the archive it creates itself, and the
digest of the controller's own `SEAL.json`. It contains zero references to the independent
seal, which did not exist when M1 was written and accepted.

Adding that binding would mean editing `maintenance.py`, which is the load-bearing code
manifest, in the middle of a run that has already executed five phases against it. That
manifest has been unchanged at `d921cd35…` through every step, and an unbroken load-bearing
binding is worth more than a convenience reference inside one receipt.

The same assurance is available without touching it. After finalize runs I will verify that
its archive and the independent archive cover byte-identical content for every sealed member,
and record that equivalence. Two archives written by two different actors over the same bytes,
each verified against the same seal, is stronger evidence than one archive naming the other.

The independent seal remains committed in provenance, with its digests, and is preserved
regardless of what finalize records.

## The command

```bash
cd /home/rohit/maez/research/native_continuity_a1_provenance_s5_calibration_01
sha256sum owner_grant.json

cd /home/rohit/maez/research/native_continuity_a1_s5_maintenance_m1_2026_09_16
sudo python3 maintenance.py finalize --grant-sha256 <the value you just read>
```

Read the digest from the file yourself. Expect a minute or two: it compresses about 2.8 GiB,
re-reads every archived member to check it against the seal, probes resources, and takes a
2,747-entry snapshot. It prints nothing on success.

It does not restore anything. Restoration is the next separate authorization.

## On refusal

Preserve the evidence, do not retry, do not restore. The phase is consumed on failure. The
independent seal already guarantees the raw evidence survives whatever happens to the phase.

## Not authorized

restore, restore-body, restore-graphical, verify-restored, any retry, any segfault
diagnosis, and any scientific interpretation.

Machine-readable form: `a1_s5_finalize_failed_authorized_2026-09-16.json`.
