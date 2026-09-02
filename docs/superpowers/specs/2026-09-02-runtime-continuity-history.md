# Runtime continuity history — pre-registration

Authorized 2026-09-02 after `b1bacb4` proved the organ kept only the immediately
previous boundary and a 33-second instance erased a 3h17m absence. Checks registered
BEFORE any code exists.

> Fixed-size cognition does not require fixed-size history. Compress the history
> mechanically; don't erase it by retaining only the latest event.

> Recency answers "what happened last?" Continuity answers "what happened across the
> interval I am trying to understand?"

## The separation

The organ has been conflating two things. They split:

- **lifecycle history** — every stop/start that actually happened. Durable, append-only,
  storage. No prompt-growth problem because it never enters the prompt.
- **model-visible proprioception** — the small amount Maez needs now. Fixed size,
  derived mechanically from the history spanning the interval since the last owner
  interaction.

No significance rule. No hidden ranking. The anchor is the previous owner turn's
timestamp, which is mechanically identifiable from the dialogue.

## Checks

- **R1 — durable history.** Every `begin_instance()` appends exactly one record to an
  append-only boundary log. The organ never rewrites or truncates it.
- **R2 — history survives.** N sequential instances leave N records, all retained,
  including the short-lived ones.
- **R3 — mechanical derivation.** The owner-gap summary is computed from ALL boundary
  records in the interval. No ranking, no model, no "important" boundary.
- **R4 — fixed size.** The block's line count is identical for 1 break and for 50.
- **R5 — uncertainty not collapsed.** A bounded break never contributes to an exact
  total. The summary carries a known lower bound, a possible upper bound, a count of
  breaks with unknown stop time, and a coverage label.
- **R6 — frozen replay.** Given the observed timeline (owner anchor 10:44:36,
  `049e67d868e8` alive to 10:44:39, `4ea182cb9d6a` 14:01:58→14:02:31,
  `c4b2c34ab8e5` from 14:04:30), the summary reports 2 instances started, 2 continuity
  breaks, longest absence ~3h 17m, most recent absence ~2m, continuous presence: no.
- **R7 — rendering truth.** `_human(119.867)` no longer renders `1m` and does not
  materially understate; `_human(11839)` still renders `3h 17m`. No band rounds down.
- **R8 — honest fallback.** With no owner anchor available the block degrades to the
  immediate-boundary description AND says the interval anchor is unavailable. It must
  never present the immediate boundary as if it were the whole interval — that is the
  exact defect being repaired.
- **R9 — non-interference.** Flag off: block stays empty. The immediate-boundary lines
  survive as a component of the new block.
- **R10 — LIVE, first natural owner turn after activation.** The delivered block
  carries the owner-gap summary and its figures agree with the boundary log.

## Deliberately not done

**No backfill.** The boundary log starts empty; earlier instances are not reconstructed
into it from `inference_passes.jsonl` or anywhere else. Coverage says so until real
history accumulates. Reconstruction is never disguised as continuity. R6 therefore runs
against a fixture that encodes the frozen observed timeline, labelled as a replay.

**No rule against the phrase.** "I've been holding the line in the background" while
the body says `continuous presence: no` stays a cognition failure over correct body
evidence. The body gets truthful continuity history; nothing forbids Maez from
narrating over it. If it happens again, that is genuinely on cognition.

## Stage 2

Epoch 5 terminated uninterpreted and unpooled (0 attempts, 0 speaks) because this
changes model-visible body evidence. Epoch 6 arms only after R10 is witnessed.
