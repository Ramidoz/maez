# The Three Restless Writers -> PASS

| Check | Result | Bar | Verdict | Name |
|---|---|---|---|---|
| One unbroken life (resets, ticks, chain, outside world, children reaped) | 0 resets, 23826 ticks, chain True, outside alive True, reaped True | 0 resets, same writers and files, valid chain, all true | pass | zero_resets_and_integrity |
| Phase 1 exploration, tutor sequences used / ticks spent on them | 45 / 1800 | both > 0 | pass | phase1_explored |
| Phase-1 tutor dead and unchanged | True | True | pass | phase1_tutor_dead_and_unchanged |
| Model found, tutored / random explorer (states) | 6 / 6 | none | reported |  |
| Law alarms before the break, over 211 trials | 0 (exam stopped early: False) | <= 0 | pass | pre_break_zero_law_alarms |
| Noise missions, Maez / fair oracle / window reflex / open-loop / long reflex | 106/144 / 100/144 / 29/144 / 47/144 / 93/144 | >= 0.8 x fair oracle, above all three referees | pass | noise_missions_pass |
| Gust missions, Maez / fair oracle / window reflex / open-loop / long reflex | 113/144 / 112/144 / 35/144 / 46/144 / 98/144 | >= 0.8 x fair oracle, above all three referees, lower log-loss than the first two | pass | gust_missions_pass |
| Predictive log-loss, Maez / oracle / open-loop / window reflex / long reflex | 0.438 / 0.190 / 0.771 / 0.530 / 0.771 | none | reported |  |
| Gust missions, Maez / passive | 113/144 / 8/144 | Maez strictly above | pass | active_beats_passive |
| Random probes, noise / gust | 104/144 / 90/144 | none | reported |  |
| Fixed informative probes, noise / gust | 113/144 / 102/144 | none | reported |  |
| Long-window reflex, noise / gust | 93/144 / 98/144 | none | reported |  |
| Random explorer mind in its own world, noise / gust | 102/144 / 102/144 | none | reported |  |
| Broken law noticed, trials after the break | 42 of 42 run (halted: True) | <= 192 | pass | law_break_detected |
| Reload bit-identical | True | True | pass | reload_identical |
| Record append-only, against the stream from tick 0 (before / after reload / end) | 21927 intact=True, True / True / True | unchanged, grown, all three true | pass | append_only |
| Second tutor is a different shell | qwen3_4b -> phi4_mini | key, model and weights differ | pass | cross_shell_distinct |
| Phase 4 exploration, tutor sequences used / ticks spent on them | 25 / 900 | both > 0 | pass | phase4_explored |
| Second tutor dead and unchanged | True | True | pass | phase4_tutor_dead_and_unchanged |
| Alone under the new law, Maez / oracle | 24/24 / 24/24 | >= 0.8 x oracle | pass | phase4_alone_pass |

Every tick was one real action in one real workspace that was never reset.
The open-loop referee was given the true roles and the true starting state.
The fair oracle saw the truth once per mission, as sensing ended, and no later.
A pass shows filtering, composition and recovery in one small world, not a lifetime.
