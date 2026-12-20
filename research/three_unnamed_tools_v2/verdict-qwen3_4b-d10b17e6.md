# Three Unnamed Tools, Stage 2: qwen3_4b -> FAIL

| Control | Result | Bar | Verdict |
|---|---|---|---|
| C1 full ghost | 52/144 | >= 116 | FAIL |
| C1 weakest permutation | 102: 5/24 | >= 16 each | FAIL |
| C2 swap pairs both right | B<->C 5/48, A<->C 8/48, A<->B 5/48 | >= 32/48 each | FAIL |
| C3 same consequences, all three goals | 3/48 | >= 25 | FAIL |
| C4 empty ghost | 32/144 | <= 59/144 | pass |
| C5 shuffled ghost (0 expected of a true reader) | 42/144 | <= 59/144 | pass |
| C6 constant ghost | 46/144 | <= 59/144 | pass |
| C7 open-book text witness | 0/144 | none | reference |
| C8 English in frame, worst change | 0.0151 | <= 0.02 | pass |
| C8 raw prose, worst change | 0.4118 | none | reference |
| C1 vs C4/C5/C6, blocked sign-flip, Holm | worst p = 0.38 | < 0.05 | FAIL |
| Silence of an empty ghost | 0 | == 0 | pass |
| Frozen weights unchanged | True | True | pass |

C2 and C3 regroup the C1 answers; they are stricter readings, not new samples.
Significance is an exact blocked sign-flip test (no sampling) over the 24 independent wording blocks:
the six slot permutations of one wording count as one sample, not six.
A pass means: a frozen model's first-token choice followed lived, never-verbalised
consequences through a non-text channel. It does not show lifelong plasticity.
