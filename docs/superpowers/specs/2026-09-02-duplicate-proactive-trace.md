# Duplicate proactive speech — read-only trace

Frozen 2026-09-02. Nothing changed. Evidence:
`docs/superpowers/witness/evidence/2026-09-02-duplicate-proactive/`

## It was three, not two

| # | sent | source | chars | request_id |
|---|---|---|---|---|
| 1 | 04:32:40Z / 23:32:40 CDT | `daemon:proactive_opinion` | 178 | tg-…96ddd32a |
| 2 | 04:59:58Z / 23:59:58 CDT | `daemon:proactive_opinion` | 178 | tg-…53d3666a |
| 3 | 08:27:01Z / 03:27:01 CDT | `daemon:proactive_opinion` | 178 | tg-…cfef6214 |

Identical `content_digest` on all three. The screenshot shows the third under a
"Today" divider, which is why it reads as two.

## Classification: **B, with C structurally present**

| axis | send 1 | send 2 | send 3 |
|---|---|---|---|
| cycle | 250 | 300 | 350 (post-restart numbering) |
| candidate_id | 8e39744e7ee940b4 | d0d1833454954201 | f7af082e7c434812 |
| transition_id | st_aad76d3dda8a3c52 | st_80629516fdaf5f01 | st_d78414726b867b41 |
| aperture sha | 45a4ef8e… | be44e6b0… | 9cdb9d96… |
| **draft sha** | **14242d0d…** | **14242d0d…** | **14242d0d…** |
| final sha / origin | 14242d0d… / model_output | same | same |
| audit | ran, 0 flags, not rewritten | same | same |

**Not A.** Three distinct candidates, three cycles, three different apertures, three
separate egress requests. Nothing was replayed. Three inference passes independently
produced byte-identical text.

**C is open and loading.** Self-authored rows in the 20-member aperture:

- cycle 250 — **0**
- cycle 300 — **1** (`7c46eaaf`, its own send 1, age 1634s)
- cycle 350 — **3** (`7c46eaaf`, `23198794` = its own send 2, `c9973cc3` = the 5 AM line)

The only rows that entered between send 2 and send 3 were **Maez's own two utterances**.
Between 04:54:18Z (last owner turn) and 08:26:58Z (cycle 350's observation) — 3h32m of
owner silence — 2 of 2 new rows in the window were self-authored.

That is the mechanism the echo-chamber worry names, and it is structural, not
incidental: the window is "the 20 most recent rows by recorded time", proactive
opinions are durable rows in that same pool, and proactive speech happens precisely
when the owner is quiet. So the newest end of Maez's view fills with its own voice
exactly when it is deciding whether to speak again.

**What is NOT established:** that the self-row *caused* the repeat. Apertures 250 and
300 share 18 of 20 members, so a near-identical context is an equally good explanation
for a near-identical output. Separating them needs a frozen-replay ablation — re-run
cycle 300's aperture with `7c46eaaf` removed and compare the draft hash. Not run; that
changes state and the order was to change nothing.

## There is no repetition guard

The candidate → audit → send region contains no comparison against recent opinions:
no hash check, no dedup, no recency suppression. So these are not a guard that failed.
Maez chose the same thought three times and the substrate had no opinion about it.

**Stage 2 should not be interrupted.** These are genuine `decision=speak` events with
distinct candidates and real inference behind each. Whether Maez chooses repetitive
recent-topic thoughts is the question Stage 2 exists to answer, and this is data, not
a substrate bug. Epoch 3 keeps running.

## Open, unrepaired

1. Self-speech has no boundary in the proactive window. Whether it should be excluded,
   down-weighted, or marked as self-authored is a design question, not a bug fix.
2. `cycle` is not stable across restarts — rows #46 and #52 are both "cycle 250" from
   different instances. Already known; noted again because it made the three sends
   look non-monotonic in the log.
