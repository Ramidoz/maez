# RECONSTRUCTED AFTER 2026-09-16 HOST PANIC

# Live body interval adopted; M1 refusal preserved

Date of the adoption: 2026-09-16. Date of this reconstruction: 2026-09-16, after the reboot.

> **This is a semantic reconstruction, not a byte-identical recovery.** The original file was
> written at 15:34:36 CDT and committed as `2c700cd36ca8a7d709c588f8b584373ced332d89`. The host
> kernel panicked about 23 seconds later. The file's bytes and all six of the commit's objects
> reached disk as zero-length files. The original bytes are lost and cannot be recovered. The
> wording below is new. It does not claim to match the original. Every fact it states comes from
> an artifact that survived, listed under Authorities.

## Standing

At adoption, before the panic:

`A1_S5_LIVE_BODY_INTERVAL_ADOPTED / M1_REFUSAL_PRESERVED`

Now, after the reboot:

`ADOPTED_INTERVAL_ENDED_IN_UNCONTROLLED_HOST_PANIC / RESTORE_GRAPHICAL_NEVER_LAUNCHED /
ADOPTION_PHASES_INAPPLICABLE / RECORD_RECONSTRUCTED`

The lost commit's subject survives in the reflog:

```
provenance(a1): live body interval adopted; M1 refusal preserved, graphical authorized
```

So the original record also authorized `restore-graphical`. That authorization is void. Its
subject no longer exists, and the phase never launched.

## Authorities

Every fact in this record comes from one of these. Digests were checked when this record was
written.

| artifact | sha256 | role |
|---|---|---|
| `research/native_continuity_a1_s5_live_body_adoption_run_01/live-body-adopted.json` | `75d75287fbfa004e7853a3604e656660259cb04e4d18f64c61ef5929235fedcd` | the adoption receipt, written by the controller at 15:31:01 |
| `…/adopt-verified-live-body/standing.json` | `d46f29811a1aa652612039f3a6afbab134b1a5796dbaddf646d50791be33769d` | phase standing PASS |
| `…/adopt-verified-live-body/command-*.json` | 27 files | the phase's command record |
| `research/native_continuity_a1_s5_live_body_adoption_2026_09_16/package_manifest.json` | `d52b7c42c87afb0ba62b021e6473ed471eed6e3106c0e8d3c29fe4072262ac2a` | adoption package, zero drifted members |
| `…/adoption.py` | `b74a6eb4a413db9a352ba3ae1dfaac7ff493f067e7e0e6678acdf6f8e6739eda` | adoption controller |
| `research/native_continuity_a1_owner_maintenance_s5_01/restore-body/failure.json` | `398715057fce0727ccc6b433db23997b2ca345644fe13e4d3c83908e520f0307` | M1's refusal |
| `research/native_continuity_a1_owner_maintenance_s5_01/body-restart-claim.json` | `01a74420f8df2ee981a9083f38a988d9e6b0c65518835d489dec1062fa7a8e52` | M1's consumed restart claim |
| `research/native_continuity_a1_s5_maintenance_m1_2026_09_16/code_manifest.json` | `d921cd35348808f94a34acb9756953281bcf655f47d8877e7d86872331a1c954` | M1 code, zero drifted members |
| `research/native_continuity_a1_s5_host_panic_2026_09_16/package_manifest.json` | `b8ee2bce4059341a8e89a04cca19d06803be8548adfd3b0ed9606bf7715d5b09` | preserved panic evidence |
| `…/crashed-kernel-dmesg.txt` | `76afe5cfe555476d04c7ae4edb3aa9120f9ac9fba6be26a5029d7870bc74f4c3` | the crashed kernel's log, from kdump |
| `.git/logs/HEAD` | mutable, not pinned | the lost commit's subject and time, and the recovery entry |
| `docs/provenance/a1_s5_restore_graphical_never_launched_host_panic_2026-09-16.md` and `.json` | not pinned here, left untouched | the incident record |
| `logs/body/bus/segments.jsonl` and the `dev`, `res`, `unit` channels | live and still growing, not pinned | the body's own record of the break |
| the systemd user manager and `journalctl --list-boots` | live observations | the post-reboot body and the boot ids |

Not relied on: my pre-panic independent verification of the adoption did run and reported no
failures. Its only surviving trace is the session conversation log, which is not an
authority. No fact below depends on it.

## Known before the panic

All of this comes from the adoption receipt and the artifacts it names. The receipt was
written at 15:31:01 in boot `eec65611-7fe3-40f4-b4de-b8d8d967011d`.

### The subject

```
pid         1909002
birth tick  49816188
invocation  71ded088f06b494e8d8a5f0a204efb21
boot        eec65611-7fe3-40f4-b4de-b8d8d967011d
started     2026-09-16 15:12:13 CDT
```

At adoption the subject was active and running with zero restarts. The receipt's standing is
`BODY_LIVE_INTERVAL_INDEPENDENTLY_ADOPTED`, and the phase standing is PASS. The phase issued 27
commands, all read-only and all exiting zero: 26 `systemctl --user show` reads and one
`git merge-base --is-ancestor` check of the body repair commit. The receipt records that the
package started no body. No body start, restart or stop command exists in the controller.

### M1's refusal, preserved

M1's `restore-body` launched the body once, then refused with
`BODY_LAUNCHED_PROCESS_CHANGED:["environment"]` and standing `FAILED_STOP_NO_RETRY`. The receipt
records the refusal digest `398715057fce…`, `converted_to_pass: false`, and M1's code manifest
`d921cd35…`. The refusal remains a failure in the history. The adoption sits beside it and does
not replace it.

### Launch bindings

The receipt records `launch_bindings_verified: true` and 45 bound body source and configuration
files.

### The environment adjudication

- Both pre-images had 38 durable keys, and no key was unique to either side.
- Exactly one key changed, `PATH`.
  - The two `PATH` values hold the same set of directories. None was added or removed.
  - `~/.local/bin` and `/snap/bin` appear more than once.
  - The receipt classifies the difference as ordering and duplication only.
- All four session-context variables were absent on both sides, and the session-context
  difference report was empty.
- H1's own report named `environment` as the only durable difference, `PATH` as the only
  changed key, and the interval as fresh.
- The receipt records `h1_changed_globally: false` and
  `path_excluded_from_durable_identity: false`.

### Where PATH came from

- The user manager's block carried the live `PATH`, and every restored service inherited it.
- The body unit sets no `PATH`.
- Its interpreter is the absolute path `/home/rohit/maez/.venv/bin/python`.
- The receipt records `body_execution_depends_on_path: false`.

### Body evidence, from M1's own validators

```
bus segment        bus_aeb690762ee1
channel segments   dev seg_961f5f3a2f00, net seg_a22d49dcbf49, proc seg_9f0b5cecb50d,
                   res seg_54e95f2bd840, unit seg_9eb36d6b30c9
new interruptions  0
registry events    10
process standing   FRESH_SEGMENT_CAPPED_NO_PROCESS_OUTPUT
retention cap      536870912
consumer admissions 0
```

### Canonical health

Port 8080 reported `qwen38-27b`, port 8081 reported `maez-judge`, Maez was alive, and the web
surface returned 200.

### Preserved evidence

Both calibration file sets had zero drift: 253 attempt files and 6 custody files. The failed
calibration evidence was untouched.

### The adoption's monotonic stamp

The receipt's interval ends at `end_ns 499287835557204`, which is 499,287.8 seconds of uptime
in boot `eec65611…`.

## Learned after the reboot

### The panic

Per the crashed kernel's log, preserved from kdump, the oops happened at 499,527.6 seconds of
uptime in the same boot. That is 239.8 seconds after the adoption stamp, on the same monotonic
clock.

```
BUG: kernel NULL pointer dereference, address: 0000000000000059
RIP: 0010:pick_task_fair+0x39/0x140
CPU 5  PID 1907411  Comm: llama-server
```

The oopsing task was Maez's restored brain, not the body. Pid 1909002 does not appear anywhere
in that log.

### The boots

| boot id | span |
|---|---|
| `eec65611…` | the maintenance boot; its journal ends at 15:34:27 with no shutdown sequence |
| `d84f013c…` | 15:35:06 to 15:39:28, the kdump capture kernel |
| `36eaa1af…` | from 15:40:11, the ordinary boot |

### The adopted interval ended in the panic

- **Last records:** the subject's segments hold records up to 499,446.7 seconds in `unit` and
  499,434.2 seconds in `res`, which is 80.9 and 93.4 seconds before the panic. Anything written
  closer to the panic may have been lost with unflushed pages.
- **The body's own record:** the bus ledger shows `bus_aeb690762ee1` never closed, then a
  `bus_interruption` row, then `bus_847591282ddb`, opened with `restart_after_interruption`
  and `previous_segment_id: bus_aeb690762ee1`. The post-reboot body recorded the break and
  chained to the adopted interval.
- **Closure:** there was no intentional closure. The interval ended no later than the panic,
  and nothing shows it stopping earlier.
- **Pid 1909002:** it does not exist now.

### restore-graphical never launched

- The adoption run directory holds only `adopt-verified-live-body/` and
  `live-body-adopted.json`. There is no `restore-graphical` directory, no
  `graphical-restored.json` and no failure receipt.
- The maintenance boot's last `sudo` was the adoption, at 15:30:54.
- The crashed kernel's log records nothing between about 15:31 and the oops.
- The current boot had no `sudo` when this was examined.

### The current body is a different runtime

```
pid         5657
invocation  65ffc7fbabe44b329ee0545fa5651806
boot        36eaa1af-8301-4278-9fde-f79d62155a71
started     2026-09-16 15:40:41 CDT, by the user manager at boot
```

**It is not the adopted interval.** It has a different pid, invocation and boot. Its segments
are different too, including `dev seg_46a5ec9942f8`, `res seg_e2640f99bea8`,
`unit seg_f2fbb2c1417c` and bus `bus_847591282ddb`. Nothing in this record, and nothing in the
adoption receipt, describes or adopts it.

### The adoption package's remaining phases do not apply

`restore-graphical` and `verify-restored` are pinned to pid 1909002. They would refuse at the
subject check. They must not be run.

### The repository

- The commit that carried the original of this file, `2c700cd3…`, was corrupted: its commit
  object and five tree and blob objects are zero bytes.
- The owner reports these recovery steps:
  - backed up `.git`;
  - quarantined the six empty objects, without deleting them;
  - quarantined the two zero-byte originals of this record outside the repository;
  - moved `main` back to `2f5d4e37ce53f015f73e7657fcd5760878cea3f6`;
  - separately quarantined two zero-byte `refs/codex/turn-diffs` refs.
- Checked for this record:
  - `main` resolves to `2f5d4e37…`;
  - `git fsck --full --no-reflogs --no-dangling` exits zero;
  - none of the six objects remains in `.git/objects`;
  - no empty loose object or empty ref remains;
  - the reflog holds the lost commit's subject at 15:34:36 CDT and the recovery entry.
- The two codex refs are dated 2026-07-10 and 2026-07-19. They are pre-existing malformed refs,
  not damage from this panic.

## Unrecoverable

- The original bytes of this file and of its JSON companion.
- The original wording, including its exact list of checks and whatever phrasing accompanied
  the `restore-graphical` authorization.
- The original commit's tree.

## Not done

Nothing was started, stopped, rerun or repaired in producing this record. No historical receipt
was rewritten. The incident record for the panic was not modified. Nothing is committed.

Machine-readable companion: `a1_s5_live_body_adopted_2026-09-16.json`, also reconstructed.
