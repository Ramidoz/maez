# FAILED finalize verified; archives equivalent; canonical restore authorized

Date: 2026-09-16

## Standing

`A1_S5_FAILED_FINALIZE_VERIFIED / ARCHIVES_EQUIVALENT / RESTORE_AUTHORIZED /
RESTORE_BODY_NOT_AUTHORIZED`

50 read-only checks, zero failures. Nothing restored.

## The finalize receipt

Phase standing PASS, no failure receipt, consumed phases the frozen prefix
`q0 → stop-canonical → q2 → start-ready → finalize`.

```
native_status      FAILED
terminal_outcome   CALIBRATION_FAILED_EVIDENCE_SEALED
scientific_result  false
protected_equality true
native_seal_sha256 3403f7241220febe8589218fd0d750ea553ef0e4e0dc2cebca5c9c35e3d67075
archive_sha256     43cd09b0199f7763c7593359a8c9996ec34ee537c7a8d11e8d62356455cdbccf
```

The seal digest is the value precomputed before the phase ran and still equals the live
`SEAL.json`. Every field is what the FAILED route was specified to produce, including the
explicit absence of a scientific result.

## Census preserved exactly

The seal still verifies at FAILED over 252 members. Eighteen launches of sixty, all eighteen
reaped, seventeen at return code zero and one at -11. Nothing rounded the census up or
reinterpreted it.

## The controller archive against every sealed member

The archive digest matches the receipt. All 252 sealed members are present and every one
matches its sealed digest, with zero mismatches. The archive's raw membership equals the seal
exactly, and it also carries `SEAL.json` and all six custody files.

## Two archives, written by two actors, compared member by member

Neither archive was modified. Both were opened read-only.

| | files | size |
|---|---|---|
| controller archive | 259 | 2,772.4 MiB |
| independent archive | 261 | 2,772.4 MiB |

Normalising the two different root layouts to the path each file holds under the calibration
directory:

- 259 files common to both, with **zero digest disagreements**
- nothing present only in the controller archive
- two files present only in the independent one, `owner_grant.json` and `owner_grant.sha256`,
  which the independent seal deliberately included and the controller's archive does not cover
- the controller's file set is a strict subset of the independent one

Both were then checked against the live tree rather than only against each other: 259 and 261
files respectively, zero disagreements each. The equivalence is anchored, not merely mutual.

This is the assurance promised in place of the binding the frozen controller could not make.
Two independent archives over the same bytes, each verified against the same seal and against
the live tree, rather than one archive naming the other.

## No residue, no drift, no result

The recorded probe shows zero GPU clients, no research process, no protected writable handles
and no calibration cgroup. Live now: zero GPU clients and no controller, worker or model
process. The protected snapshot still equals the Q2 exit snapshot across 2,747 entries and
epochs still equal Q0.

No analysis, comparison, publication or score receipt exists anywhere in the run, and no
calibration receipt file was produced. The scientific path was never entered.

## Restore admission

Admitted, with `restoration-ready.json` present and `bindings(False)` accepted.

Twelve units will start, in this order: llama-server, llama-judge, maez-subscription-proxy,
maez-searxng, minicheck-verifier, maez, maez-web, maez-slice-a-checker, and the three timers,
then maez-watchdog. All twelve are inactive now with unchanged configuration.

The body is not among them and the phase contains no reference to it; the body returns in its
own phase. The graphical units are not among them either.

After starting, restore requires a fresh pid and invocation for each unit, healthy runtime for
the services, the two model identities to match Q0 exactly at `qwen38-27b` and `maez-judge`,
the 35-entry configuration snapshot to match Q0, organism health on 11435 and the web surface
on 11437.

The terminal outcome `CALIBRATION_FAILED_EVIDENCE_SEALED` admits a body restart later, and no
recovery flag is set, so the body route is open when you authorize it.

## Not authorized

restore-body, restore-graphical, verify-restored, retry, segfault diagnosis, scientific
interpretation.

Machine-readable form: `a1_s5_finalize_verified_restore_authorized_2026-09-16.json`.
