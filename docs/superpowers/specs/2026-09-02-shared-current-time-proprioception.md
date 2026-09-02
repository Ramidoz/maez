# Shared owner-turn current-time proprioception — pre-registration

Authorized 2026-09-02 after R10 closed. Checks registered BEFORE implementation.

## Claim, narrowly

> Every owner-turn planner and focused-synthesis pass receives the same canonical
> current-time fact, produced once for that turn.

Availability only. Correct temporal reasoning stays unproven and is not claimed.
P8 closed the *proactive* path; closing a path is not closing a sense.

## Checks

- **C1** exactly one `current_clock_fact()` read per owner turn (AST: one call site on
  the owner path; runtime: one read per turn).
- **C2** exactly one rendered clock string derived from that fact — not re-rendered per
  consumer.
- **C3** the planner's model-visible input contains that exact string.
- **C4** focused synthesis receives the **same rendered string**, passed in — not a
  second clock read.
- **C5** both the full and lean focused paths carry it.
- **C6** the fact carries local time, date, timezone name, UTC offset, UTC timestamp,
  and a provenance label.
- **C7** no daypart-only substitute anywhere on this path.
- **C8** no new `datetime.now()` / `strftime()` implementation is introduced.
- **C9** the proactive path keeps using the same canonical producer.
- **C10** the autonomous cycle's byte-stable system message is unchanged — that path
  already carries a clock in its dynamic prompt and its KV-cache reuse must not be
  broken.
- **C11** model-visible owner-turn bytes differ from before only by the intended clock
  block.
- **C12** the trace records enough to join the clock fact to BOTH the planner and the
  synthesis inference pass.

## The live witness — by hashes

> canonical rendered clock block → planner input component → synthesis input component,
> both pointing at the same clock fact for the same turn.

The trace will carry `clock_fact`, `clock_block_sha256`, and the sha256 of the exact
assembled string handed to each of the two passes. The grader asserts each recorded
string-hash equals one of that pass's `input_components` sha256. That is hash identity
at the wire for both consumers, not a structural argument.

**Anatomical note, established before writing anything.** The planner's `msg0:system`
is only ~79 characters; the assembled context (soul, runtime presence, capability
registry, history) rides in its **user** message (~19k chars). Focused synthesis is the
other way round (`msg0:system` ~1.7k). So the checks bind by hash containment, never by
message index, and the actual layout on each path will be recorded rather than assumed.

## Scope held

**No mass migration.** The ~9 remaining `datetime.now()` / `strftime()` sites stay put.
They will be classified first, because a record timestamp, a date partition key, a
circadian bucket, a timeout clock and "what time is it now?" are different semantics
that happen to share a library call.

> One canonical wall-clock nerve for cognition; other clocks remain separate when they
> measure different things.

**No instruction.** Nothing tells Maez to know or state the time. The body gets a fact.

## Stage 2

Epoch 6 arms only after the live witness passes and this closes.
