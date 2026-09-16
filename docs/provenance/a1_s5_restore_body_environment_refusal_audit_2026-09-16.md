# restore-body refused on PATH; classified, body independently healthy

Date: 2026-09-16

## Classification

`H1_DURABLE_ENVIRONMENT_SCHEMA_DEFECT`

The drift is real. Exactly one environment key differs, and H1 detected it correctly. But the
key is ambient user-manager state, not a property of the body, and the durable schema should
not have been carrying it.

Read-only audit. The body was not stopped, restarted or touched. Nothing was rerun, deleted
or rewritten.

## 1. Live state

```
maez-body-shadow.service  active / running
MainPID      1909002          (Q0 was 1804105)
birth tick   49816188         (Q0 was 42360858)
invocation   71ded088f06b494e8d8a5f0a204efb21   (Q0 was 96e4ab14…)
NRestarts    0
cgroup       /user.slice/user-1000.slice/user@1000.service/app.slice/maez-body-shadow.service
started      2026-09-16 15:12:13 CDT
```

The exclusive restart claim exists and records the prior invocation and closure digest. The
failure receipt exists at `398715057fce0727ccc6b433db23997b2ca345644fe13e4d3c83908e520f0307`
with message `BODY_LAUNCHED_PROCESS_CHANGED:["environment"]` and standing
`FAILED_STOP_NO_RETRY`. No `body-new-interval.json` was written.

The phase issued 17 commands, of which **exactly one** was a start, returning zero. One body
start occurred.

## 2. The environment refusal, decomposed

Both durable pre-images hold 38 keys. No key is only in one side.

**Exactly one key differs: `PATH`.**

```
Q0   /home/rohit/.cargo/bin:/home/rohit/.local/bin:/usr/local/sbin:…
now  /home/rohit/.local/bin:/home/rohit/.local/bin:/home/rohit/.cargo/bin:/home/rohit/.local/bin:/usr/local/sbin:…
```

### The four session-context variables were excluded correctly

| variable | in Q0 durable env | in fresh durable env | in raw `/proc` environ |
|---|---|---|---|
| DISPLAY | no | no | no |
| WAYLAND_DISPLAY | no | no | no |
| XAUTHORITY | no | no | no |
| GNOME_SETUP_DISPLAY | no | no | no |

Q0 recorded all four as absent and the fresh body records all four as absent. The exclusion
worked exactly as intended on both sides, and the session-context difference report is empty.
The three runtime-only fields were likewise excluded on both sides while present in the raw
environ, so that mechanism works too.

### Where PATH came from, traced rather than assumed

The user manager's own environment block now carries the new PATH, and the manager never
restarted: pid 2660, invocation `2f4f4837…`, `NRestarts 0`, active since 2026-09-10. Its
mutable environment block was changed in place while it kept running.

Every user unit started after that change inherited it. All twelve canonical units restored
at 15:02 and 15:03 carry the identical new PATH, not only the body at 15:12. The body is
simply the only unit whose process environment M1 pins against a Q0 pre-image, so it is the
only one that could refuse.

The body unit fragment sets `MAEZ_HOME`, `MAEZ_PROVENANCE_CLASS` and `PYTHONUNBUFFERED` and
does not set PATH. Nothing in the shell profiles, user units or environment generators calls
`import-environment` or `set-environment`; the mutation's author is not established by this
audit and is recorded as unknown. What is established is that it is manager-level and
unit-independent.

### What the change does and does not do

| | |
|---|---|
| directory set | identical, nothing added, nothing lost |
| difference | `~/.local/bin` duplicated twice more, and ordered before `~/.cargo/bin` |
| names present in both those directories | none, so no resolution can flip |
| how the body resolves its executable | absolute interpreter path and a pinned working directory |

The body resolves nothing through PATH. The difference is real and carries no executional
consequence for it.

## 3. H1 itself

```
durable         exe, exe_sha256, argv_sha256, unit_files, control_group, environment
interval        pid, birth, invocation_id
session context DISPLAY, WAYLAND_DISPLAY, XAUTHORITY, GNOME_SETUP_DISPLAY
runtime only    INVOCATION_ID, JOURNAL_STREAM, SYSTEMD_EXEC_PID
rule            durable environment is every key except runtime-only and session-context
```

The refusal reproduces from `process_identity.decompose` and `compare` alone, with
`durable_differences` naming `environment` and its changed list naming `PATH`. The probe read
correctly and the module is byte-identical to the qualified hardening module.

**Test coverage for this exact case: none.** The suite covers an injected variable, a changed
`MAEZ_PROVENANCE_CLASS` and a removed contract variable. All three are contract variables the
unit itself sets. No test distinguishes a variable inherited from the user manager, which can
change for every unit at once without anything about the body changing.

That is why the classification is a schema defect rather than actual drift. H1 fixed exactly
this class after R1 by enumerating four graphical variables. The class recurred through a
fifth variable it did not enumerate.

`H1_SESSION_CONTEXT_EXCLUSION_NOT_APPLIED` is disproved. `BODY_IDENTITY_PROBE_DEFECT` is
disproved. `ACTUAL_DURABLE_ENVIRONMENT_DRIFT` is true at face value and is recorded as such,
but it describes the symptom rather than the fault.

## 4. The body launch, audited independently of the validator's refusal

Through M1's own `verify_prefixes` and `validate_restart`:

```
bus segment        bus_aeb690762ee1          exactly one, fresh
channel segments   proc, net, unit, res, dev  exactly one fresh each
new interruptions  0
registry events    10
process standing   FRESH_SEGMENT_CAPPED_NO_PROCESS_OUTPUT
retention cap      536870912
consumer cognition admissions 0
```

Bindings: 45 bound source and configuration files exact, interpreter exact, 42-file body code
census equal to Q0, all seven pinned unit properties match, the unit argv is unchanged, and
the running executable, argv digest and executable digest are identical to Q0.

Interval: pid, birth tick and invocation all differ from Q0, zero restarts, active and
running.

Appended records: every historical prefix unchanged and append-only across 13 channels, and
the appended region contains no gap, no loss, no conflict, no reference error, no admission,
no `consumer.use` and no non-start segment opening.

Lineage: the fresh bus segment opened with `open_reason: start` and
`previous_segment_id: None`, which is correct. Predecessor linkage is reserved for
`restart_after_interruption`; a clean start after an intentional closure does not chain. The
segment this maintenance closed, `bus_ab13de00ee21`, is closed. The one other unclosed row,
`bus_294c3a8450ce`, is the historical segment ended by an interruption long ago, whose
successor chain already records it.

Canonical: all twelve units active, port 8080 healthy at `qwen38-27b`, port 8081 healthy at
`maez-judge`, Maez alive on 11435, web 200 on 11437. Both graphical units still stopped.

Failed calibration evidence: 253 attempt files and 6 custody files byte-exact, controller seal
`3403f724…`, controller archive `43cd09b0…`, independent seal `3342a67d…` and independent
archive `e00f6c99…` all unchanged.

**The body is independently healthy by every check M1 itself would have applied after the
environment comparison.**

## Four instrument errors of mine in this cycle

Recorded because the pattern matters more than any one instance.

1. A process scan matched the shell running it, during canonical-stop verification.
2. A verification process segfaulted reading 512 MiB and 450 MiB sinks whole.
3. The same self-matching process scan, repeated at the calibration start admission.
4. In this audit, two mis-staged predicates: the full protected snapshot after restore, and
   `verify_no_predecessor` after the body was live. Plus a naive live-segment scan that
   conflated the historical unresolved segment with the current one and produced three
   spurious failures.

Every one was mine and none implicated Maez. M1's own validators got each case right.

## 5. Continuation design, for owner ruling

The body is live, healthy and correctly evidenced, and M1 refused before writing its interval
receipt. The one-shot semantics must hold: the restart claim is consumed, the failure receipt
is history, and `restore-body` must never run again in this run.

Proposed: a narrow adoption package that adopts **this exact already-live interval** on the
strength of the evidence above, rather than restarting anything.

It would, under a separate owner authorization:

- bind the live interval by pid 1909002, birth tick 49816188 and invocation `71ded088…`
- re-verify every check in section 4 at execution time and refuse on any difference
- record the environment difference explicitly as `PATH`, with the traced finding that the
  user manager's block changed while the manager never restarted and that all twelve canonical
  units carry the same value
- write an interval receipt that M1's `verify-restored` can consume, without rewriting the
  refusal
- refuse if a second body interval, a second claim, or any body restart has occurred
- change nothing in M1, whose code manifest stays `d921cd35…`

It would not: restart the body, stop it, patch its environment, delete or alter the claim,
rewrite the failure receipt, relax H1, or add PATH to the exclusion list. Whether PATH belongs
in durable identity is a separate ruling to take deliberately, after restoration, not as a
convenience now.

The alternative, if you judge the body genuinely wrong: the evidence above is what you would
act on, and the required owner action would be an authorized stop followed by a new
disposition. Nothing in this audit supports that reading.

## Standing

`A1_S5_RESTORE_BODY_POSTLAUNCH_REFUSED / BODY_INDEPENDENTLY_HEALTHY /
CAUSE_H1_DURABLE_ENVIRONMENT_SCHEMA_DEFECT / ADOPTION_DESIGN_AWAITING_RULING /
GRAPHICAL_RESTORE_NOT_AUTHORIZED / FAILED_CALIBRATION_EVIDENCE_PRESERVED`

Machine-readable form: `a1_s5_restore_body_environment_refusal_audit_2026-09-16.json`.
