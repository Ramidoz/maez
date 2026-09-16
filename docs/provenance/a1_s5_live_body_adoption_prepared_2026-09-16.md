# Live-body adoption prepared; M1 refusal preserved

Date: 2026-09-16

## Standing

`A1_S5_LIVE_BODY_ADOPTION_PREPARED / M1_REFUSAL_PRESERVED /
GRAPHICAL_RESTORE_NOT_AUTHORIZED`

Nothing executed. The adoption run directory does not exist.

## Package

```
research/native_continuity_a1_s5_live_body_adoption_2026_09_16
package manifest  d52b7c42c87afb0ba62b021e6473ed471eed6e3106c0e8d3c29fe4072262ac2a
adoption.py       b74a6eb4a413db9a352ba3ae1dfaac7ff493f067e7e0e6678acdf6f8e6739eda
test_adoption.py  b3fc487bf9124820643f93e38c14aa3eaff28c514e73da7f0e196203c90c14b4
OWNER_HANDOFF.md  b97e063f093d0d3ec5b765ccec030aa4cfdb55bec66beef8d473be85bc620431
run directory     native_continuity_a1_s5_live_body_adoption_run_01   (absent)
```

M1 is imported for its validators and never written. The package has its own run directory.

## Subject

```
pid         1909002
birth tick  49816188
invocation  71ded088f06b494e8d8a5f0a204efb21
```

Every phase re-verifies all three and refuses on any difference, and the adoption phase
re-reads the subject after every other check and refuses if it moved meanwhile.

## The load-bearing safety property

The package contains no body start, restart or stop. A test walks the syntax tree and asserts
that no command call anywhere names the body unit, that exactly one start call exists in the
whole controller, and that it is the graphical one driven by a pinned two-unit constant.
Further tests assert no stop, restart, kill, reset-failed or isolate string exists anywhere,
and that every durable write targets this package's own run or phase directory.

## Adoption predicates

Subject identity and health. Executable digest, argv digest, unit files and the 42-file code
census against Q0. The 45 bound body source and configuration files, and the running
interpreter against the pinned resolution.

Environment: both complete normalized pre-images recorded, key sets identical, exactly one
changed key, that key `PATH`, both values exactly as adjudicated, the two PATH directory sets
identical, the difference ordering and duplication only, the four session-context variables
absent from both durable pre-images, and H1's own report agreeing.

Manager independence: the user manager's block carries the live value, every restored service
inherits it, the body unit sets no PATH, and its interpreter is an absolute path.

Body evidence, through M1's own validators: one fresh bus segment `bus_aeb690762ee1`, the five
named channel segments, zero new interruptions, ten registry events, the capped-process
standing, zero consumer admissions, every historical prefix append-only.

Canonical: twelve units healthy, both model identities, Maez alive, web 200, configuration
snapshot and epochs equal to Q0.

Preserved: M1's refusal receipt and standing, its restart claim, the absence of an interval
receipt, its code manifest and every member, its four receipts, the controller seal and
archive, the independent seal and archive, all 253 attempt and 6 custody files, and the FAILED
terminal outcome with no scientific result.

## Dry run

Every predicate was exercised read-only, with the root-only `runuser` addressing replaced by a
direct user-manager read and the package itself unmodified. All seven groups pass.

```
preserved evidence      253 attempt, 6 custody, drift 0
subject                 pid 1909002, birth 49816188
launch bindings         45 bound files
environment             changed = ['PATH'], 38 keys each side, none unique to either
                        directory set identical, nothing added or removed
                        duplicated: ~/.local/bin and /snap/bin
                        session context: none present on either side
manager independence    9 services inherit the same PATH, body unit sets none,
                        interpreter /home/rohit/maez/.venv/bin/python, absolute
body evidence           bus_aeb690762ee1, 10 registry events
canonical health        8080 qwen38-27b, 8081 maez-judge
```

The dry run wrote nothing.

## M1 and the failed calibration evidence are unchanged

M1's code manifest is `d921cd35…` with zero drifted members across all ten. Its Q0, Q2 and
start-ready receipts are at their accepted digests. `restore-body` is consumed, its failure
receipt is `398715057fce…` with standing `FAILED_STOP_NO_RETRY`, and no interval receipt was
ever written. The refusal is history and is not converted to a pass.

All 253 attempt files and 6 custody files are byte-exact. The controller seal, controller
archive, independent seal and independent archive are all at their accepted digests, and the
terminal outcome still reads FAILED with `scientific_result` false.

## What this does not decide

Whether `PATH` belongs in durable identity. H1 is unchanged, `PATH` is not excluded, and two
tests assert both. The evidence here justifies adopting this one interval; it does not license
a global change. That ruling is yours to take deliberately, after restoration.

## Not authorized

`restore-graphical`, `verify-restored`, and every A1 action.

Machine-readable form: `a1_s5_live_body_adoption_prepared_2026-09-16.json`.
