# Continuous Living Body — FAILED

- mode: `real`, seed `0`, tag `e137ef7c5ba77fc5`
- life: 3236 ticks, 0 resets, hottest core at any moment 66.0 C, invalid actions 0
- outside pushes against the outside world's own journal: {"verified": true, "asked": 148, "controlled_ticks": 2806, "wrong_ticks": 0, "unasked_ticks": 0}

| Check | Result |
|---|---|
| `zero_resets_and_integrity` | pass |
| `phase1_explored` | pass |
| `phase1_tutor_dead_and_unchanged` | pass |
| `prediction_all_channels_pass` | FAIL |
| `prediction_thermal_only_pass` | FAIL |
| `attribution_all_channels_pass` | FAIL |
| `attribution_thermal_only_pass` | pass |
| `control_pass` | FAIL |
| `pre_break_zero_law_alarms` | pass |
| `detector_not_deaf` | pass |
| `law_break_detected` | pass |
| `reload_identical` | pass |
| `append_only` | pass |
| `cross_shell_distinct` | pass |
| `phase4_explored` | pass |
| `phase4_tutor_dead_and_unchanged` | pass |
| `phase4_alone_pass` | FAIL |

## Prediction (paired blocks, alpha 0.01)

| Rival | all channels | thermal only |
|---|---|---|
| persistence | 0W/40L/0T p=1 | 35W/5L/0T p=5e-06 |
| static_linear | 40W/0L/0T p=5e-06 | 13W/27L/0T p=0.9957 |
| open_loop | 40W/0L/0T p=5e-06 | 30W/10L/0T p=0.02998 |
| action_blind | 34W/6L/0T p=5e-06 | 32W/8L/0T p=5e-05 |

## Who caused it? (accuracy)

| Judge | all channels | thermal only |
|---|---|---|
| Maez | 0.50 | 0.88 |
| magnitude | 0.65 | 0.62 |
| action_only | 0.50 | 0.50 |
| static_residual | 0.50 | 0.70 |

| Maez, by what truly happened | all channels | thermal only |
|---|---|---|
| I rest, outside rests | 0/10 | 9/10 |
| I rest, outside pushes | 10/10 | 10/10 |
| I act, outside rests | 0/10 | 6/10 |
| I act, outside pushes | 10/10 | 10/10 |

## Control with the tutor dead (share of scored samples inside the band)

| Agent | all blocks | gust blocks | distance outside band | target readings that arrived | Maez against it |
|---|---|---|---|---|---|
| maez | 0.30 | 0.33 | 0.66 | 1.00 |  |
| blind_mpc | 0.23 | 0.26 | 0.91 | 1.00 | 9W/6L/1T p=0.05847 (its 16 gust blocks) |
| open_loop | 0.26 | 0.25 | 0.81 | 1.00 | 8W/8L/0T p=0.1181 (its 16 gust blocks) |
| BangBangThermostat | 0.30 | 0.34 | 1.02 | 1.00 | reported, never a bar |
| passive | 0.33 | 0.45 | 1.01 | 1.00 | 10W/2L/0T p=0.01025 (its 12 all blocks) |
| random | 0.20 | 0.15 | 1.47 | 1.00 | 10W/2L/0T p=0.003662 (its 12 all blocks) |

- every control gust falls on the clusters beside the one being held; an outside load on the held cluster itself is asked about in attribution, not here. Measured on the desktop, one outside processor alone reads 45 C and with the muscle beside it 47-49 C: the two share one warm spot, so there is almost nothing left for easing off to answer. Control first ran both kinds; over 12 twin lives the mind lost about a third of the same-cluster blocks, and they were then taken out
- open_loop is the mind as it stood at consolidation, told every action since and shown nothing: the same one that is the open-loop rival in prediction; blind_mpc is the living mind steering without its sense of the outside; passive and random run a balanced part of the blocks
- distance outside the band, neighbour (16 blocks): maez 0.56, blind_mpc 0.90, open_loop 0.83, thermostat 0.91, passive 0.73, random 1.60
- distance outside the band, none (4 blocks): maez 1.04, blind_mpc 0.96, open_loop 0.72, thermostat 1.47, passive 1.56, random 1.20

## The law

- before the break: 58 challenges (24 under a gust), 0 alarms, up to 1 axes certified; stopped early: False
- of those, asked to finish certification: {"axes": 3, "wanted": 2, "cap": 18, "extra_challenges": 18, "certified": 1}
- after the rewiring: {"detected": true, "detection_challenges": 64, "wiring_before": [0, 1, 2], "wiring_after": [1, 2, 0], "ticks_after_alarm": 0}

## After the shell swap

- reload: {"digest_before": "3776321de596af4027af8de4beaff48d87480c79cebb82bc829209bd350ea375", "digest_subprocess": "3776321de596af4027af8de4beaff48d87480c79cebb82bc829209bd350ea375", "digest_loaded": "3776321de596af4027af8de4beaff48d87480c79cebb82bc829209bd350ea375", "heavy_modules": [], "record_length": 2482, "record_length_expected": 2482, "returncode": 0, "admitted": true}
- record matches the runner's log: {"before_reload": true, "after_reload": true, "final": true}
- alone, prediction vs persistence: all 0W/16L/0T p=1; thermal only 16W/0L/0T p=1.526e-05
- alone, prediction vs static_linear: all 16W/0L/0T p=1.526e-05; thermal only 0W/16L/0T p=1
- alone, prediction vs action_blind: all 10W/6L/0T p=0.01534; thermal only 16W/0L/0T p=1.526e-05
- alone, control vs passive: 9W/3L/0T p=0.06763
- alone, control vs random: 7W/4L/1T p=0.05859
- alone, control means: {"maez": 0.2416666666666667, "passive": 0.25833333333333336, "random": 0.19999999999999998}

## Random explorer in a world of its own (reported, never a bar)

- not run: random_arm is off
