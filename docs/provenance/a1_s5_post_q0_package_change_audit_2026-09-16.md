# Post-Q0 package change: audited, non load-bearing

Date: 2026-09-16

## Verdict

`POST_Q0_PACKAGE_CHANGE_NON_LOAD_BEARING / Q0_AND_GRANT_STILL_VALID`

Read-only throughout. Nothing was modified. Live state is unchanged:
`A1_S5_CANONICAL_STOP_VERIFIED / GRAPHICAL_GPU_QUIESCENCE_NOT_YET_EXECUTED /
CALIBRATION_NOT_AUTHORIZED`.

## Exactly what changed after Q0

Q0 was written at 13:17. Four files in the M1 directory changed after that, and nothing else
anywhere.

| file | change | at |
|---|---|---|
| `graphical_quiescence_check.py` | added | 13:40 |
| `OWNER_HANDOFF_GRAPHICAL.md` | added | 13:41 |
| `test_m1_bindings.py` | one assertion migrated | 13:41 |
| `package_manifest.json` | resealed to cover the above | 13:41 |

## Are any of them inside the Q0 protected state?

No. None of the four lies under any of the 51 protected roots, and the M1 directory itself is
under none of them. The roots are the memory, config and logs trees, the creation manifest,
the daemon shutdown marker, the user configuration directory, and 45 unit fragment files. The
research tree is not protected state and never was.

None of the four appears in the 35-entry protected configuration snapshot, whose keys are all
under `config/`. That snapshot still reproduces exactly, and the epochs still reproduce.

The full 2,747-entry protected snapshot over all 51 roots recomputes cleanly. There is no Q2
baseline yet for it to differ from, because `Q2.json` does not exist.

## Does Q0 bind the M1 package manifest?

No. `Q0.json` contains neither the old digest, nor the new one, nor the code manifest digest,
nor the strings `package_manifest`, `code_manifest` or the M1 directory name. Q0 records
service identities, the body, configuration, epochs, resources and the grant digest. It
records nothing about the maintenance package that produced it.

## Does the grant bind it?

No. The grant's nine bindings are baseline, census, closure, config, critical libraries,
external provenance amendment, resource plan, runtime and supervision attachment. It
references no M1 manifest and not the M1 directory at all. The grant binds the S5 executable
package, not the maintenance package.

## Do the frozen admission paths accept the tree right now?

Run directly rather than reimplemented:

- `bindings(authority=True)`, the path Q0, Q2 and start-ready all call: **accepted**. It
  verified the code manifest, the supervision witness, the framing witness, the grant digest,
  `controller.verify_grant` against the S5 package's computed bindings, and the twelve-by-sixty
  census.
- `bindings(authority=False)`, the restore-side path: **accepted**.
- `phase_admission('q2')`: **admitted**.
- start-ready, finalize and restore refuse only on their missing predecessors, which is the
  correct ordering refusal and not a binding failure.
- The start-ready components evaluable now all hold: the grant-hash file equals the grant
  digest, the attempt is pristine, custody is empty, epochs are unchanged.

Zero drift in the M1 code manifest, the S5 closure, the supervision witness and the framing
witness.

## Are the two new files outside every binding that matters?

Yes, mechanically.

Neither is in M1's ten-member code manifest, which is what `bindings()` verifies before every
phase. Neither is in the 72-member S5 closure. Neither is named by the supervision or framing
witness. No file in M1's code manifest references either by name.

The migrated test assertion is in `test_m1_bindings.py`, which is likewise in no closure. It
cannot affect any admitted executable set.

## The one place the phrase appears in a closure, resolved

The S5 closure contains a member whose name contains `package_manifest`:
`history/supersession2-package_manifest.json`. That is a historical record inside the S5
package, unchanged, with zero closure drift. It has nothing to do with M1.

No package manifest anywhere is a member of any load-bearing closure.

## The point worth keeping

The M1 package manifest is a human, out-of-band inventory. It answers "did anything in this
directory change". The M1 code manifest is the machine binding. It answers "will a phase
refuse". They are not the same set and never were: ten members against forty-six.

An owner verifying only the package manifest is checking something the machinery does not
check, and an owner verifying only the code manifest would not have noticed these four
changes at all. Both are worth reading, for different questions. This audit exists because
the package manifest moved, which is exactly the signal it is there to give.

## Unchanged during the audit

All thirteen canonical units still stopped. The calibration unit inactive and dead at PID 0.
Both graphical units still active, teardown not executed. Body pid 1804105 still gone.
Consumed phases still `q0` and `stop-canonical`. `Q0.json` digest and grant digest both
unchanged. One GPU compute app still present, as before.

Machine-readable form: `a1_s5_post_q0_package_change_audit_2026-09-16.json`.
