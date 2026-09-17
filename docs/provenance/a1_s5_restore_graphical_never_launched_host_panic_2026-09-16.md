# restore-graphical never launched; the host kernel panicked first

Date: 2026-09-16

## Verdict

`RESTORE_GRAPHICAL_NEVER_LAUNCHED`

`HOST_KERNEL_PANIC_1534 / ADOPTED_BODY_INTERVAL_ENDED_BY_CRASH /
GRAPHICAL_AND_BODY_RESTARTED_BY_BOOT_NOT_BY_PHASE / ON_DISK_EVIDENCE_INTACT /
TMPFS_STATE_LOST / ADOPTION_PHASES_NOW_INAPPLICABLE`

Read-only investigation. Nothing was started, stopped, rerun or repaired.

## Why the phase never launched

- The bound run directory holds only `adopt-verified-live-body/` and
  `live-body-adopted.json`. No `restore-graphical/` directory, no `graphical-restored.json`,
  no failure receipt. The controller creates the phase directory before doing anything else.
- In the maintenance boot, the last `sudo` was the adoption, 15:30:54 to 15:31:01. The
  journal persisted through 15:34:27 with nothing further.
- The journal lost about 32 seconds before the panic. The crashed kernel's own ring buffer,
  captured by kdump and complete to the panic, covers that gap and records nothing between
  about 15:31 and the oops.
- The current boot has no `sudo` at all.

## What happened instead

Three boots:

| boot | id | span | what it was |
|---|---|---|---|
| -2 | `eec65611…` | 2026-09-10 20:49 to 09-16 15:34:27 | the whole maintenance cycle; journal stops mid-stream |
| -1 | `d84f013c…` | 15:35:06 to 15:39:28 | kdump capture kernel |
| 0 | `36eaa1af…` | 15:40:11 onward | ordinary boot |

At about 15:34:59 the kernel oopsed and panicked:

```
BUG: kernel NULL pointer dereference, address: 0000000000000059
RIP: 0010:pick_task_fair+0x39/0x140
CPU: 5  PID: 1907411  Comm: llama-server  Tainted: W O  7.0.0-31-generic
```

The task was Maez's restored brain, inside a `sched_yield` syscall. kdump saved a vmcore
to `/var/crash/202609161538`. The capture kernel's GPU failed to initialise, which is
expected when a capture kernel does not reset the device, and it then warm-rebooted. In the
current boot the NVIDIA open module 595.84 loaded cleanly with no fault lines.

### Precursors in the crashed kernel

`BUG: scheduling while atomic … /0x00000002`, a leaked preempt count, in unrelated
processes:

| approx. time | process |
|---|---|
| 09-15 18:54:26 | python3.14, first occurrence, on a timer-interrupt return from pure user code, taint O only |
| 09-16 12:53:57 | llama-server (the pre-maintenance instance) |
| 09-16 14:36:31 | native_worker pid 1905946 |
| 09-16 14:51:35 to 14:52:25 | python3 pid 1906769, five times, during finalize |
| 09-16 15:11:00 | llama-server pid 1907411 |
| 09-16 15:34:59 | the oops, same llama-server |

Root cause, kernel versus out-of-tree module, is unresolved.

### The calibration coincidence, operational only

Pid 1905946 is `cal0-2048-31-repeat2`, the one calibration worker that exited -11. The
kernel logged its libc segfault and a scheduling-while-atomic for the same pid in the same
second, 14:36:31. The FAILED calibration coincides exactly with this host fault on the
failing worker. Coincidence is established; causation is not. No scientific interpretation
follows, and none is made.

### A correction of mine

My verification process that segfaulted at 13:33:38 during the canonical-stop check was
pid 1896927. I attributed it to allocation pressure from reading whole sinks. That was not
established. On a host with this fault its cause is unknown, and the earlier attribution is
withdrawn.

### Finalize integrity survives this

Five scheduling-while-atomic warnings hit the finalize process while it wrote the 2.8 GiB
archive. The integrity claim never rested on kernel health: the archive was verified
member by member against the seal and against the independently written archive, and both
still verify byte-exact after the crash.

## Current state

**Body.** A third interval: pid 5657, invocation `65ffc7fb…`, started 15:40:41 by the user
manager at boot, zero restarts. The adopted subject, pid 1909002, died in the panic without
an intentional closure. Its sinks are expected to carry an unclosed segment and the new
interval an interruption. Not yet audited.

**Graphical.** `gdm` pid 2777 and `gnome-remote-desktop` pid 3381, both started at boot
because the default target is `graphical.target`, `display-manager.service` points at gdm3,
and GDM autologin is enabled for rohit.

**Canonical Maez.** All nine services and three timers are running, started by boot.
llama-server holds 18.8 GiB of GPU memory. Whether every restarted identity still equals
Q0, including the judge binary path, is not yet checked.

**Lost with tmpfs.** Every native A1 unit fragment in `/run/systemd/system`, including the
S5 calibration unit, r2, r3 and the four qualification units. The r3 failed latch, now
`not-found`. The preserved replicate failed latch, now inactive and dead under a new
invocation. The accepted graphical-quiescence receipt `/tmp/graphical-quiescence.json`,
whose digest `60192539…` survives only in committed provenance. None of those losses came
from any maintenance or adoption phase.

**Intact on disk.** M1's code manifest and all ten members. The Q0, Q2 and start-ready
receipts. M1's restore-body refusal at `398715057fce…`. The adoption package and its
receipt `75d75287…`. The controller seal and archive, the independent seal and archive, the
grant, and all 253 attempt and 6 custody files.

## Consequence for the adoption package

Its subject no longer exists. `restore-graphical` would refuse at the subject check with
`SUBJECT_PID_CHANGED`, and would also meet an already-active gdm on a non-Q0 invocation.
Running it would only consume the phase. Its remaining phases are inapplicable and should
not be run.

## Preserved evidence

`research/native_continuity_a1_s5_host_panic_2026_09_16`, package manifest
`b8ee2bce4059341a8e89a04cca19d06803be8548adfd3b0ed9606bf7715d5b09`: the crashed kernel's
decoded dmesg `76afe5cf…`, the capture boot journal, and the maintenance boot's final ten
minutes. The source crash report is `f9d4ce3e…`; the vmcore directory is root-only and was
not copied.

Machine-readable form: `a1_s5_restore_graphical_never_launched_host_panic_2026-09-16.json`.

## The repository was damaged too

At 15:34:36, twenty-three seconds before the panic, a commit landed on `main`:

```
2c700cd3  provenance(a1): live body interval adopted; M1 refusal preserved, graphical authorized
```

This was the adoption-verification record from my turn that the crash cut off. Its commit
object and its five tree and blob objects are all zero bytes, and so are its two
working-tree files, `a1_s5_live_body_adopted_2026-09-16.md` and `.json`. Neither the data nor
the objects reached disk. `refs/heads/main` still points at the empty commit, so git cannot
parse HEAD and no commit is possible, including this one.

The parent commit `2f5d4e37` and its history verify intact. Nothing else outside `.git`
written in the interrupted turn's window was truncated. Two zero-byte `refs/codex/...` refs
date from July and are unrelated.

That lost record also authorized `restore-graphical`. The owner may never have received it,
and it is moot now that its subject is gone.

Repair touches `.git` and needs owner authorization. This record stays uncommitted until then.
