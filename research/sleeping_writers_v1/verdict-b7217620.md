# The Four Sleeping Writers -> PASS

| Check | Result | Bar | Verdict |
|---|---|---|---|
| Phase 1 hidden distance, tutored / random | 4 / 4 | <= 4 | pass |
| Real interactions, tutored / random | 9681 / 9681 | equal | pass |
| Phase 1 exploration, tutor proposals used / prefixes explored | 57 / 57 | both > 0 | pass |
| Transition ranks, tutored / random (state dim 10 / 10) | [10, 10, 10, 10, 10, 10, 10] / [8, 8, 8, 8, 8, 8, 8] | none | reported |
| Phase-1 tutor dead and unchanged | True | True | pass |
| Test A familiar | 24/24 | >= 24 | pass |
| Test B unseen histories, pairs | 24/24 | >= 24 | pass |
| Count-reflex referee, Test B | 0/24 | <= 0 | pass |
| Scrambled-operator control, Test B | 0/24 | <= 23 | pass |
| Wrong-order-history control, Test B | 0/24 | <= 23 | pass |
| Nearest-history referee, Test A / Test B | 24/24, 0/24 | none | reported |
| Count-reflex referee, Test A | 17/24 | none | reported |
| Random explorer mind, Test A / Test B | 24/24, 0/24 | none | reported |
| Test D fresh randomness after unplug | 12/12 | >= 12 | pass |
| Phase 3 broken law flagged | 12/12 | >= 12 | pass |
| Phase 3 false alarms on the old law | 0/12 | <= 0 | pass |
| Phase 4 reload bit-identical | True | True | pass |
| Phase 4 record append-only, lived before / after the swap | 2075 intact=True / 4336 | unchanged and grown | pass |
| Phase 4 tutor is a different shell | qwen3_4b -> phi4_mini | key, model and weights differ | pass |
| Phase 4 exploration, tutor proposals used / prefixes explored | 43 / 43 | both > 0 | pass |
| Phase 4 second tutor dead and unchanged | True | True | pass |
| Phase 4 alone under the new law | 12/12 | >= 12 | pass |

Every mission was verified on the real disk with both tutors dead.
If the random explorer mind matches the tutored one, the tutor added nothing here.
A pass shows composition over one small hidden state; it does not show a lifetime.
