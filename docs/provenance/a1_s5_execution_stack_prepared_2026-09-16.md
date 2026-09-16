# A1 S5 execution stack: prepared, nothing executed

Date: 2026-09-16

## Standing

`A1_S5_EXECUTION_STACK_PREPARED / BODY_STOP_POLICY_PRESERVED / CALIBRATION_UNIT_NOT_INSTALLED /
FRESH_GRANT_NOT_ISSUED / NO_EXECUTION`

Nothing was installed, started, stopped, granted or run. No canonical service was touched.
The body has been continuously alive throughout at pid 1804105, invocation
`96e4ab14a2e44ee4bed4047a4f0a4f3f`, zero restarts.

## Owner decision recorded

The frozen body stop and restart semantics are preserved for this A1 retry. The framing
episode stands as evidence that the body can remain live during GPU-exclusive model work, and
is recorded for a future "body remains live during maintenance" revision. It is not adopted
now, because S5 already carries the one intended scientific-path change and changing body
liveness would also move the Q2 protected-write assumptions and the restoration contract. The
body stop is intentional maintenance, not evidence of failure.

## Three packages

| package | seal | standing |
|---|---|---|
| `native_continuity_a1_s5_maintenance_m1_2026_09_16` | package `e63cf187c8ebb32bce0d7044bfba20137e0929dab8085f4f647c9792af964787`, code `d921cd35348808f94a34acb9756953281bcf655f47d8877e7d86872331a1c954` | prepared, not executed |
| `native_continuity_a1_s5_calibration_unit_staging_2026_09_16` | binding `77a1764e46f1094c5699b86813c6e53433d0480ab9b2bc299c757e53c7cd27f7` | not installed |
| `native_continuity_a1_s5_grant_preparation_2026_09_16` | package `ad6e6f5f4253e2a30769a22d3f7cefa3d565a0dd6c24d5b18613d07d67124b13` | not issued |

203 offline tests pass across the three: 169, 13 and 21. No unexplained failure.

## Preserved qualifications, bound and not rerun

S5 supervision, the six real-native framing cases and the checkpoint-inspector qualification
are treated as frozen prerequisites. Their seals were verified loose and inside their
archives during preparation, and the maintenance controller re-verifies them before every
phase. The framing witness additionally asserts that the inspector digest it pins is the
digest of the inspector the executable package will run, so an inspector swap refuses.

## Two defects closed in the maintenance lane

**A sealed FAILED calibration now reaches a fresh body interval.** R4 admitted a body restart
only on a COMPLETE seal. The real failed attempt sealed FAILED with 57 files and 4 reaped
launches, which restored the canonical services and left the body stopped with no qualified
route forward. Both calibration outcomes are now typed and both reach restoration, under
identical census, reaping, archive-hash, protected-state, epoch and residue checks. The
failed route records no scientific result. A failed maintenance phase still refuses and still
requires an owner disposition.

**Graphical restoration is a phase with a receipt**, ordered after the body's fresh interval
and before verification. That ordering is safe only because H1 keeps the four graphical
session variables out of durable identity, which is the exact condition that produced the
historical R1 refusal.

## Scientific interpretation unchanged

Twelve fixtures, five workers each, sixty workers. A pass still requires the frozen numerical
and greedy agreement criteria: absolute tolerance 1e-4, relative tolerance 1e-5, total
variation 1e-5, exact greedy equality, both conditions required. Expected agreement between
restored state and the appropriate controls remains success. Checkpoint-hash equality is not
a threshold, divergence from replay is not a success criterion, the 512 and 2048 fixture
labels carry no long-history claim, and no retention-across-later-updates claim is made. The
donor save and resume arm will be the first live native restoration in the calibration.

## Two admission facts that would have been easy to get wrong

The grant's nonce is not a free choice. The supervision wrapper requires it to be the
attachment's own attempt nonce, `45e0e122…`. A freshly generated nonce is well formed and
would still be refused.

A short grant expiry truncates rather than refuses. Each worker spawn is bounded by the
smaller of thirty minutes and the time remaining, so an expiry that runs out mid-run shortens
the remaining workers instead of stopping cleanly.

## Surfaced, not acted on

Two superseded calibration units remain installed in `/run/systemd/system`: the r2 unit
inactive and the r3 unit in the failed state, which is the preserved latch from the failed
attempt. Nothing removes them and nothing resets them. Both are reported at every isolation
probe and refuse the run if either becomes active. They live in a tmpfs and will disappear at
the next boot.

## Remaining owner actions, in order

1. Verify the three package seals out of band.
2. Install the S5 calibration unit, separately authorized, then inspect it independently.
3. Create the fresh grant, separately authorized.
4. Only then the maintenance cycle and the calibration.

Machine-readable form: `a1_s5_execution_stack_prepared_2026-09-16.json`.
