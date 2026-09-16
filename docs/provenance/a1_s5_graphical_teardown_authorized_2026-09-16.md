# Graphical and GPU teardown: procedure written down, not quoted

Date: 2026-09-16

## The finding that has to come first

M1 has no frozen graphical or GPU teardown handoff. It never did.

M1 freezes the *target* of quiescence, in `q2.py`, and it records the two graphical units at
Q0 so it can check them later, and it restores them in the `restore-graphical` phase. Nothing
in the controller stops them. M1's documents state that teardown is an owner procedure
outside the controller and go no further. The only written procedure is in the superseded R3
handoff, pinned to a consumed run and a superseded target.

So the commands returned for this step are not a quotation of a frozen M1 handoff. They are
written now from two named sources: the acceptance contract frozen in M1's own `q2.py`, which
is authoritative, and the historical R3 text, which is the ordinary way to satisfy it. Saying
otherwise would have been a false provenance claim about the most consequential remaining
manual step in the cycle.

## What was added to M1

`OWNER_HANDOFF_GRAPHICAL.md`, which states the above in its opening lines rather than
presenting itself as frozen, and `graphical_quiescence_check.py`, a read-only verifier.

Neither file sits on any phase execution path, so `code_manifest.json` is unchanged at
`d921cd35…` with zero drifted members and `bindings()` is unaffected. The package manifest
moved from `98373535…` to
`7fda35f516552dc891694ccd85fb6249dca5f10c503fee0fd0585b558c8ca49b`.

## The frozen acceptance contract

From `validate_resources`, refused unless at both observations: no GPU clients, no research
process, no calibration cgroup, no writable handle on a protected path, at least 100 GiB free,
memory observable, every stopped unit and the calibration unit inactive and dead at PID 0 with
no control group, and the calibration unit at zero restarts. The GPU census is parsed by
`gpu_clients_xml`, which refuses an unparseable or unexpected payload rather than reading past
it.

Zero GPU compute clients is the sufficient target. Unknown survivors block. No blind kill
appears anywhere.

## Pre-teardown census

Three clients, all graphical, 776 MiB of 24,564 MiB.

| pid | process | memory | type |
|---|---|---|---|
| 1862395 | `gnome-remote-desktop-daemon` | 392 MiB | C+G |
| 1862600 | `gnome-shell` | 321 MiB | G |
| 1863000 | `Xwayland` | 8 MiB | G |

The first is the main process of `gnome-remote-desktop.service`. The other two belong to
seated session 253 on `tty2`.

## The checker, dry-run before teardown

Run unprivileged now, it reports 21 checks with exactly six failures, and they are exactly
the six graphical items: gdm stopped, remote desktop stopped, zero GPU clients, no graphical
GPU process, no graphical process anywhere, no seated session. Everything else already
passes, including all thirteen canonical units still stopped, the body process still gone,
the calibration unit inactive, the grant valid with 46.7 hours left, and no Q2 evidence.

That is the correct pre-state: the tool fails on precisely what the teardown is meant to
change and on nothing else.

The protected writable-handle gate needs root, because an unprivileged scan cannot see other
users' descriptors. Run without root the tool says which gate it could not establish rather
than passing silently.

## Preserved

SSH, networking, `systemd-logind`, the system manager and the lingering user manager. Linger
is enabled, so the user manager survives the graphical logout. No step touches any of them.

## One more stale assertion migrated

M1's own suite asserted the run directory did not exist. The authorized access phases create
it, so that half became historically false. The claim narrowed to what stays true, that this
run is distinct from every consumed predecessor and never a reopened one, and a new assertion
was added that consumed phases remain an in-order prefix with no failure receipt. 170 tests
pass.

## Not authorized

Q2, start-ready, calibration start, workers, recovery, and any restart of a canonical service
or the body.

Machine-readable form: `a1_s5_graphical_teardown_authorized_2026-09-16.json`.
