# Proactive current-time proprioception — pre-registration

Authorized 2026-09-02 after the read-only trace (`1a55969`) proved the proactive
prompt carries no representation of now. Checks registered BEFORE any evidence exists.

## Claim, narrowly

> Every proactive inference receives a fresh, canonical local-time fact in its
> model-visible input.

This closes **availability of time**. It does not claim Maez reasons correctly about
time. If Maez later says 5:00 when the prompt says 2:34, that is a different defect —
cognition, not aperture — and gets its own trace.

Not a prompt rule. No "don't guess the time." The existing canonical clock nerve is
routed into the proactive aperture, and what Maez does with it stays open.

## Checks

- **P1 — one producer.** `core/memory/perception.py` holds exactly one
  `datetime.now().astimezone()`. `snapshot()` reads its clock through
  `current_clock_fact()`, and the proactive path imports the same function. No second
  clock implementation is introduced for proactive speech.
- **P2 — the packet is mechanically complete.** The fact carries observation
  timestamp (UTC), local date/time, timezone name, UTC offset, and a provenance label
  saying this is current clock state. Every field non-empty.
- **P3 — placement.** The rendered block appears in the assembled proactive prompt,
  ahead of the archive window it must not be confused with.
- **P4 — freshness.** Two reads at different moments produce different observation
  timestamps. Nothing caches `now`.
- **P5 — receipt.** The speech-transition record carries the clock fact and the
  sha256 of the fully assembled prompt.
- **P6 — declarative only.** The block contains no instruction language, no daypart
  bucket, no reading of how the moment ought to feel.
- **P7 — non-interference.** No other prompt path changes, and `snapshot()`'s existing
  `timestamp` / `day_of_week` / `hour` / `time_of_day` fields keep their exact formats.
- **P8 — LIVE, on the first NATURAL proactive inference after activation.** The
  receipt's clock fact agrees with the host clock at assembly time, AND the receipt's
  `prompt_sha256` equals the `msg0:user` component sha256 on the matching inference
  pass.

P8 needs the two-link chain because the pass record keeps only hashes of the wire
input. Link one: the clock block is in the assembled prompt (P3, structural). Link
two: the assembled prompt IS the wire prompt (hash identity). Assembled is not sent
until something proves it.

## Stage 2

This changes model-visible proactive bytes, so Epoch 3 is terminated uninterpreted and
unpooled — 18 attempts, 2 speaks at termination, recorded unread. A fresh epoch starts
from zero only after P8 is witnessed. Support-gate Attempt 2 is independent and stays
armed.

## The principle

> Past timestamps are not a clock. An organism that can observe history still needs a
> native representation of now.
