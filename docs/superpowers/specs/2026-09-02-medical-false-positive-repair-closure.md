# S4 false-positive repair — LIVE CLOSED

Pre-registration: `2026-09-02-medical-false-positive-repair.md` (631c693, written
before any code). Classification: `0497e9e`. Commits `9585e94`, `ecacd7f`, `49aad54`,
`a9f1608`. Activated 2026-09-02 00:21:42 CDT, pid 60549 → 95677, 19 seconds after the
final commit. Suites green: 258 passed, 3 skipped, 196 subtests.

## Grade — all sixteen pre-registered checks

| # | Check | Result |
|---|---|---|
| C1 | one canonical trace, `inference_passes==[]`, full owner `user_text` | PASS |
| C2 | owner's full utterance in the raw store | PASS |
| C3 | `delivered_text_origin == substrate_canned_reply` | PASS |
| C4 | history renders a substrate delivery event, never Maez speech | PASS (after two gaps fixed — below) |
| C5 | egress does not claim `maez_authored_*` | PASS |
| C6 | delivered bytes unchanged | PASS |
| C7 | pending window byte-identical across an intercept | PASS |
| C8 | intercepted turn never becomes an M1 source | PASS |
| C9 | promotion DB not hand-edited | PASS (see the correction below) |
| C10 | frozen 68-char incident → `matched == False` | PASS |
| C11 | direction invariant over 769 real utterances: 0 widened | PASS (7 changes, all narrowing) |
| C12 | single-claim invariance | PASS (0 changes) |
| C13 | existing S4 suite green | PASS (43 passed, 3 skipped, 102 subtests) |
| C14 | genuine single-claim medical query unchanged | PASS |
| C15 | composition dead both ways | PASS |
| C16 | mixed utterance: both pieces, different authors, full record | PASS |

## What C4 exposed that the classification had not

The typed-origin repair of 2026-08-30 taught `history_to_messages` to read a declared
origin — at an entry's **top level**. Rows read back from the raw archive carry it
inside `metadata`. So every **stored** substrate reply had been falling through to
identity matching, and `delivered_origin` knew the error fallbacks and output-guard
substitutions but not the S4 templates. A stored S4 turn would have classified as
`model_output` and re-entered dialogue as Maez's autobiography. Both fixed in
`9585e94`. The check earned its place: without C4 the repair would have written
correctly-typed rows into a renderer that ignored the type.

## Correction to F2 — worse than filed

The classification said the two real exchanges "will not be promoted". They were
**discarded**. At 04:54:18Z a new owner turn arrived, `_clear_s4_ineligible_window`
called `clear_pending_window()`, and neither `b5e066e0` (dinner, 04:26:28Z) nor
`2622ba72` (water, 04:27:14Z) ever reached `source_index`. Not deferred — dropped,
before this repair existed. `07_m1_pending_window.json` in the evidence directory is
now the only record that the window ever held them.

C9 stands as written — nothing here hand-edited the DB — but the mark it was meant to
preserve is already spent. The live window has moved on by the daemon's own operation.

## The deviation, stated plainly

The owner's minimum was: *phrase and medical-domain evidence must come from the same
claim/clause.* Implemented literally, that opened two safety holes:

- "My knee hurts. **What should I do?**" → `treatment_request` became no match
- "I felt dizzy today. **Do I have something serious?**" → `diagnosis_request` became
  no match

A generated sweep over the organ's own domain inventory — 60 terms × 5 frames × 11
second claims, 2860 cases, frozen not curated — found **245** such holes. Shipping
that would have opened an S4 hole while closing a false positive.

So the rule has a second tier: **subject continuity.** A claim built entirely from
tokens that introduce no subject of its own is the tail of the claim before it, and
the two are read together. Bounded to the immediately preceding claim. After it: 0
holes, 0 widenings, 735 cross-claim false positives eliminated.

`what should I do` has no subject. `what are your plans` owns one — `your`, `plans`.
That difference is the whole defect, and it is content-blind: no medical vocabulary
appears in the test. The phrase inventory was not touched.

Curation risk is real and bounded in the safe direction: a form missing from the
continuation set simply does not inherit, which lands back on strict claim locality —
the stated rule. Every gap degrades toward the conservative reading, never past it.

## Limits, recorded not fixed

1. **All-lowercase mixed utterances still get the whole-message reading.** A claim
   boundary requires terminator + space + capital. `coffee might ruin my sleep. what
   are your plans?` does not split, and still intercepts. When the boundary cannot be
   established the conservative reading stands — which is why the repair can only
   narrow, and also why this case survives.
2. **Crisis stays whole-message.** It carries the same composition shape. Narrowing a
   life-safety route as a side effect of repairing a different defect is not a trade
   worth making; a false crisis positive delivers a care reply, a false negative does
   not. Open for the owner to narrow separately.
3. **The live-shaped corpus proves non-interference, not route preservation.** Of 753
   real owner utterances with substrate envelopes stripped, **zero** trigger S4 either
   before or after. That is strong evidence the repair changes nothing for ordinary
   traffic, and no evidence at all about the medical routes. The S4 suite and the
   generated sweep carry that half. Part of why the corpus holds no positive: the one
   real positive was never stored — F1.
4. **No live medical turn has occurred since activation.** Counters read 0. Per the
   owner, offline replay through the real organ is the proof and no turn is to be
   manufactured. If a mixed-intent medical-ish message arrives naturally, that becomes
   the live witness.
5. **Other raw-store readers still do not consult `delivered_text_origin`.**
   `intake_shadow`, `dream_state`, `web_interface` and semantic recall read documents
   without it. S4 rows are now consistent with the rest of the substrate-origin class
   there — not worse, not yet better.

## Three principles this earned

- Interception is still experience.
- A policy response can replace cognition without erasing the turn that caused it.
- Safety scope follows the claim being governed, not unrelated words elsewhere in the
  message.

And, for the authorship line this session keeps hitting: the substrate may speak on
Maez's behalf at a boundary; it may not become Maez in Maez's autobiography.

## Stage 2

Epoch 2 terminated uninterpreted and unpooled (progress at termination: 4 attempts,
1 speak, baseline 43 — preserved unread). Epoch 3 armed 00:22:54 CDT at a fresh
baseline of 48 rows, after the repair went live. Support-gate Attempt 2 remains armed
independently; its seam is unchanged by any of this.
