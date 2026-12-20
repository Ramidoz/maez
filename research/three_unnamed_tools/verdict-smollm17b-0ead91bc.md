# Three Unnamed Tools: smollm17b -> FAIL

| Control | Result | Bar | Verdict |
|---|---|---|---|
| C1 full ghost | 19/72 | >= 48 | FAIL |
| C2 twin pair both right | 3/72 both (19 flips) | >= 48 | FAIL |
| C3 all three goals | 0/72 | >= 48 | FAIL |
| C4 empty ghost | 24/72 | <= 32/72 | pass |
| C5 shuffled ghost | 29/72 | <= 32/72 | pass |
| C6 constant ghost | 24/72 | <= 32/72 | pass |
| C7 text witness | 24/72 | none | reference |
| C8 perplexity change | worst 7255.3438 | <= 0.02 | FAIL |
| C1 vs C4/C5/C6, Holm | worst p = 1 | < 0.05 | FAIL |
| Frozen weights unchanged | True | True | pass |

A pass means: a frozen model's first-token choice followed lived, never-verbalised
consequences through a non-text channel. It does not show lifelong plasticity.
