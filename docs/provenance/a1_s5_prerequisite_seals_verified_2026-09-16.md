# S5 prerequisite seals verified; calibration unit still not installed

Date: 2026-09-16

## Standing

`S5_PREREQUISITE_SEALS_VERIFIED / CALIBRATION_UNIT_NOT_INSTALLED / FRESH_GRANT_NOT_ISSUED /
SUPERSEDED_UNITS_PRESERVED / NO_EXECUTION`

62 read-only checks, 0 failures. Nothing was installed, started, stopped, reset or created.
The verification refuses under sudo by design.

## The three evidence sets

| set | seal | archive | members |
|---|---|---|---|
| S5 final supervision | `009b03872f03e85907c7d57c64d54169e438a6fb20fa18d2f3fcbfc05db3f067` | `a58d401ce002f32bddd2f7978e44d870149ccc0dabde232b4200cae50e22d793` | 112 |
| S5 supervision transition and install | `772c2f793b6a26c4cc22719259b61499131956624f3e95453f3326395e7cede9` | `ed2167d833e37b85f089c4b5d740752357251f0d0d4e18b5fdd6204fb5733ff6` | 51 |
| six-case real-native framing | closure `1f5661738813700a3f10e8d6e68d9005056a87f9e3b712a7cd0e74f7fb22e5c8` | none; six checkpoints verified directly | 6 shapes |

Both sealed sets verified loose and inside their archives, with no file under `raw/` that the
seal does not name. The framing closure has no archive, so each `native.state` was verified
against its recorded size and state digest, and each receipt still reports 128 members, an
8-byte header, a cursor equal to the byte count and byte preservation across inspection. The
per-cell delta is a constant 18,452 bytes at both history lengths.

## What else the verification established

The S5 target verifies at closure `07758ac9…` with all 72 members exact; its inspector digest
`894617dd…` equals the one the framing closure records; its attachment `24998099…` binds that
closure. M1's manifests verify, its supervision witness resolves to those two accepted runs
with exact hashes, and its framing witness pins the inspector the target will actually run.

The failed A1 attempt is byte-exact: seal `5a1554ee…` still FAILED, all 57 sealed members
exact, 58 attempt files, 6 custody files, original grant `bacf70e8…` unchanged, still 4 of 60
workers.

The body is the same live interval: pid 1804105, birth tick 42360858, invocation
`96e4ab14a2e44ee4bed4047a4f0a4f3f`, zero restarts, active and running.

Nothing fresh exists: no S5 attempt, custody, grant or grant hash, no maintenance run, and
the S5 calibration unit is still unknown to the manager.

## Superseded units preserved

The r2 unit is inactive and dead; the r3 unit is failed and failed, which is the historical
latch. Both have no process and both fragments are still in place. Nothing removed them,
nothing reset them, and nothing will. The maintenance controller refuses the run if either
becomes active.

## Package identities

| package | seal |
|---|---|
| maintenance M1 | package `e63cf187c8ebb32bce0d7044bfba20137e0929dab8085f4f647c9792af964787`, code `d921cd35348808f94a34acb9756953281bcf655f47d8877e7d86872331a1c954` |
| seal verification | `d975ef45f09a821e2576d9051c40758ed0e1df178eb9cf42127d2ad46052cadb` |
| calibration-unit staging | `6a05facbe077099382119b7e944659c24e9501d9745b5488a3164bbebe92d728` |
| grant preparation | `ad6e6f5f4253e2a30769a22d3f7cefa3d565a0dd6c24d5b18613d07d67124b13` |

The maintenance and grant seals are unchanged from acceptance, with zero drifted members.

**The staging seal changed.** The accepted value
`77a1764e46f1094c5699b86813c6e53433d0480ab9b2bc299c757e53c7cd27f7` is superseded, because the
installation handoff, the post-install inspection tool and four tests were added after
acceptance. The two executable files are byte-identical to what was accepted: `staging.py` at
`2892c08e…` and `owner_install.py` at `ba522ab2…`. The supersession is recorded inside the
manifest itself.

## Grant expiry: no schema maximum exists

The frozen schema and the attachment impose no upper bound on `expires_utc`. The only
constraints are that it parses as an ISO timestamp, carries a timezone, and is strictly in the
future at admission and again at each worker spawn. Each spawn takes its timeout as the
smaller of 1800 seconds and the time remaining, so a short expiry silently shortens the
remaining workers instead of refusing.

A 48-hour expiry is therefore permitted and is the right shape: it leaves every one of the 60
launches its full 1800-second timeout with a wide margin, and it covers owner maintenance
before and after the run. Nothing needs shortening, and nothing was shortened.

## Not authorized by this record

Installing the calibration unit, creating the grant, quiescing Maez, running any maintenance
phase, starting the calibration, and removing or resetting the superseded units.

Machine-readable form: `a1_s5_prerequisite_seals_verified_2026-09-16.json`.
