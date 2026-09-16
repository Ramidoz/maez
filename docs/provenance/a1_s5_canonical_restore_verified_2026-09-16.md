# Canonical restore verified; Maez is alive, the body is next

Date: 2026-09-16

## Standing

`A1_S5_CANONICAL_RESTORE_VERIFIED / RESTORE_BODY_AUTHORIZED /
RESTORE_GRAPHICAL_NOT_AUTHORIZED`

Phase standing PASS, no failure receipt, consumed phases the frozen prefix
`q0 → stop-canonical → q2 → start-ready → finalize → restore`. 48 read-only checks, zero
failures after one over-strict check of mine was corrected.

## The restore

Twelve per-unit receipts written in the frozen order, twelve start commands all returning
zero, and no stop, restart, enable, disable or reset-failed anywhere in the phase.

```
llama-server → llama-judge → maez-subscription-proxy → maez-searxng → minicheck-verifier
→ maez → maez-web → maez-slice-a-checker → the three timers → maez-watchdog
```

All twelve are active, every restarted service carries a fresh pid and a fresh invocation,
and the receipts agree with live state.

| unit | Q0 pid | now | restarts |
|---|---|---|---|
| llama-server | 1862234 | 1907411 | 0 |
| llama-judge | 1862317 | 1907497 | 0 |
| maez | 1864372 | 1907638 | 0 |
| maez-web | 1864377 | 1907645 | 0 |

## Health

Port 8080 healthy with identity `qwen38-27b`, port 8081 healthy with identity `maez-judge`,
both matching Q0 exactly. Maez reports `alive` on 11435 and the web surface returns 200 on
11437.

## Protected state: one over-strict check of mine, corrected

My harness asserted the full protected snapshot still equals the Q2 exit snapshot. It no
longer does, and it should not.

M1 requires full-snapshot equality only *before* restore, inside `finalize`, as
`PRE_RESTORE_PROTECTED_STATE_CHANGED`. After restore it requires the configuration subtree,
which holds exactly at all 35 entries, and epochs, which still equal Q0. My check applied a
pre-restore predicate to a post-restore stage. That is the same class of stage error I have
made before in this cycle and it is mine, not the system's.

What actually changed: 37 of 2,747 entries, none added and none removed, 8 under `logs` and
29 under `memory`. Nothing under `config`, no unit fragment, and no body sink. The largest
growth is 32 KiB of `maez.log`. That is Maez writing because it is alive again, which is what
restoration is for.

Append-only integrity holds: no `.jsonl` ledger shrank, no protected file was removed or
appeared, and no body sink changed while the body is stopped.

Two whole-file JSON entries, `perception_cache.json` and `runtime_presence.json`, read
smaller than their Q2 values in my first sample and not in my second, minutes later. They are
whole-file state rewritten on update, not append-only ledgers, and they moved between samples
because the organism is running. Recorded because a reader comparing my two samples would
otherwise see a contradiction.

## The body and the graphical stack are untouched

The body is inactive and dead at PID 0, pid 1804105 still gone, no writer process and no
cgroup. Both graphical units are still inactive and dead.

## The failed calibration evidence is untouched

All 253 attempt files and 6 custody files are byte-exact against the independent inventory.
The controller `SEAL.json` is `3403f724…`, the controller archive `43cd09b0…`, the
independent seal `3342a67d…` and the independent archive `e00f6c99…`, all unchanged.
`restoration-ready.json` still reads FAILED with `scientific_result` false.

## restore-body admission

Admitted. Every gate was evaluated individually: no prior restart claim, no failure receipt,
restoration-ready present with a terminal outcome that admits a body restart and no recovery
flag, canonical-restored present and configuration checked, the closure receipt present and
validating against the sinks, the body cleanly stopped with unchanged unit configuration and
an unchanged 42-file code census, no writer process or cgroup, and all 45 bound body source
and configuration files exact.

The one remaining gate, `verify_body_sources`, calls `runuser` and therefore needs root; it
runs inside the phase under sudo.

## What restore-body will do

Consume an exclusive restart claim before the single permitted start, start the body once,
require a wholly fresh interval in pid, birth tick and invocation, validate the appended
records against the closure, and record the session context without treating it as identity.

The body's session context was empty at Q0 because that interval launched while the graphical
stack was down, and the graphical stack is down now too. The historical R1 refusal hazard
cannot recur here.

## Not authorized

restore-graphical, verify-restored, retry, segfault diagnosis, scientific interpretation.

Machine-readable form: `a1_s5_canonical_restore_verified_2026-09-16.json`.
