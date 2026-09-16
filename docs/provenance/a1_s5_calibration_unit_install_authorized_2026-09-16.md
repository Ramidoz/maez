# S5 calibration-unit installation authorized; nothing installed yet

Date: 2026-09-16

## Standing at the time of writing

`INSTALL_AUTHORIZED_NOT_EXECUTED / CALIBRATION_UNIT_NOT_INSTALLED / FRESH_GRANT_NOT_ISSUED /
SUPERSEDED_UNITS_PRESERVED`

Target standing after the owner runs the two authorized steps:
`A1_S5_CALIBRATION_UNIT_INSTALLED_AND_INSPECTED / FRESH_GRANT_NOT_ISSUED / NO_EXECUTION`

## Staging seal: second supersession, recorded not rewritten

| seal | standing |
|---|---|
| `77a1764e46f1094c5699b86813c6e53433d0480ab9b2bc299c757e53c7cd27f7` | historical, preserved |
| `6a05facbe077099382119b7e944659c24e9501d9745b5488a3164bbebe92d728` | historical, preserved |
| `0c5989328086192ab7f2a46e59e0f414d8007239047027684919b68c1f0ee9d3` | current |

The second supersession was needed because the owner's authorization enumerated inspection
requirements the frozen inspector did not yet make. Rather than run an inspection that would
have reported fewer checks than were asked for, the inspector was extended before execution.

Added: a scan of every readable process command line for the calibration controller, wrapper
and worker, with the unreadable count reported rather than treated as absence; a search for
any calibration cgroup anywhere under the hierarchy; a comparison of all ten baselined
canonical services against their pinned pid, birth tick and invocation; the body interval
pinned at pid 1804105, birth tick 42360858, invocation `96e4ab14a2e44ee4bed4047a4f0a4f3f`,
zero restarts; and both superseded unit states named exactly, `inactive/dead` for r2 and
`failed/failed` for r3, with their fragment digests pinned.

One defect was repaired in the process. The superseded-unit check compared the sub-state
against the active-state value, so `inactive/dead` was asserted as `inactive/inactive` and
would have failed on a correct system. A dry run found it.

Both executables are byte-identical across every supersession: `staging.py` at `2892c08e…`
and `owner_install.py` at `ba522ab2…`. The install path itself has not changed since first
acceptance. The full chain is recorded inside the manifest.

## The authorized steps

One privileged install, then one unprivileged inspection.

```
binding sha-256   0c5989328086192ab7f2a46e59e0f414d8007239047027684919b68c1f0ee9d3
install           sudo python3 owner_install.py --binding-sha256 0c5989328086192ab7f2a46e59e0f414d8007239047027684919b68c1f0ee9d3
inspect           python3 inspect_installed.py --receipt evidence/owner-inspection.json
```

Both run from
`/home/rohit/maez/research/native_continuity_a1_s5_calibration_unit_staging_2026_09_16`.
The installer refuses if the manifest digest does not match the value passed, and never
infers it from the file.

## Dry run before authorization

The extended inspector was exercised against the uninstalled source fragment. Every check
that can pass before installation passed, including all the newly added ones. The nine that
failed are exactly those that require the unit to be installed: root ownership, mode,
loaded state, fragment path, static enablement, slice, working directory and the two argv
checks. Fifty checks in total.

## Prohibited by this authorization

Starting the calibration service, enabling it, creating a grant, creating the S5 attempt or
custody state, entering maintenance, and touching the preserved r2 and r3 units in any way,
including `reset-failed`.

## Preserved

The r3 failed latch is historical evidence of the failed A1 attempt and is never reset. The
prior staging seals are historical evidence and are never rewritten.

Machine-readable form: `a1_s5_calibration_unit_install_authorized_2026-09-16.json`.
