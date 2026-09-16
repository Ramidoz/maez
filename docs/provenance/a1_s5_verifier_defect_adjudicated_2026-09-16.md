# Verifier defect adjudicated; access proof not waived

Date: 2026-09-16

## Adjudication

The owner's reading is correct. The failure was a defect in my verifier, not a finding about
any seal, any package, or any live state.

`VERIFIER_PREDICATE_DEFECT / NOT_A_SEAL_VERIFICATION_FAILURE / ACCESS_PROOF_NOT_WAIVED`

## The defect, exactly

The check read:

```python
check("this verification process is not a substitute for the owner's session",
      not os.isatty(0), "controlling terminal: %s" % tty)
```

It asserted that the process running the verifier has no controlling terminal. That was an
incidental property of the runtime the check was first written in, promoted to a requirement.
An owner running the tool from an ordinary SSH terminal on `/dev/pts/2` therefore failed it,
and the run reported `SEAL_VERIFICATION_FAILED_STOP` while all 86 substantive checks passed.

The predicate is removed. It is not waived, not loosened, and not made conditional, because
there was never a real claim underneath it. What it was reaching for, that running the tool
establishes nothing about owner access, is true and is now stated as an observation.

## Is the owner's session admissible for access-begin?

Yes. The real gate in the maintenance controller is:

```python
require(remote or re.fullmatch(r'/dev/tty[0-9]+', tty),
        'INDEPENDENT_SSH_OR_PHYSICAL_TTY_REQUIRED')
```

`remote` is true whenever `SSH_CONNECTION` is set, and it short-circuits the console pattern.
A pseudo-terminal under SSH satisfies the gate. The terminal only has to exist, because
`os.ttyname` is called before the predicate and raises without one.

Verified by running the revised tool under a real pseudo-terminal, which reported
`/dev/pts/3` and admissible.

## The revision

Verifier-only. Nothing else was touched.

Certification and the access proof are now separate channels. The tool certifies read-only
prerequisite and evidence verification. It never certifies the owner access proof, which only
`access-begin`, a full disconnect and `access-confirm` can establish, and the absence of that
proof can no longer fail a run. It also reports whether the invoking session would be
admissible, so the owner does not have to reason it out.

```
certification:       S5_PREREQUISITES_AND_EVIDENCE_VERIFIED     86 checks, 0 failures
owner access proof:  OWNER_ACCESS_PROOF_PENDING                 observed, never certified
```

Twelve tests lock the separation: the removed predicate cannot return, an observation can
never become a certifying result, and an absent, begun-but-unconfirmed, or complete access
proof each produce zero certifying checks. One test asserts the admissibility logic matches
the controller's actual gate line, so the two cannot drift apart silently.

## The access nonce

A test asserts the nonce is never read, echoed or digested. The status reporter notes only
that the receipt is present, with the nonce withheld by design.

## Nothing else moved

| artifact | state |
|---|---|
| S5 closure | `07758ac9…` unchanged |
| M1 package and code manifests | `98373535…` and `d921cd35…` unchanged |
| calibration staging | `941a38dc…` unchanged |
| grant preparation | `126211850e…` unchanged |
| grant | `ac188a7d…` unchanged, hash file matches |
| installed fragment | `23101731…` unchanged |
| attempt, run directory | both still absent |

Only the read-only verifier moved, from `31cfa196…` to
`1deddb32ff241b7095a9edf10bc97069e7ceee0786195566da0da22622db2994`. Its predecessors are
recorded in its own manifest and none was rewritten.

## Standing

`S5_PREREQUISITES_AND_EVIDENCE_VERIFIED / OWNER_ACCESS_PROOF_PENDING / Q0_NOT_AUTHORIZED /
CALIBRATION_NOT_AUTHORIZED`

No live action was taken. Q0, stop-canonical, graphical shutdown, Q2, start-ready,
calibration start and worker execution all remain unauthorized.

Machine-readable form: `a1_s5_verifier_defect_adjudicated_2026-09-16.json`.
