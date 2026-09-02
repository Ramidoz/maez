# Shared temporal proprioception — LIVE CLOSED

Authorized 2026-09-02, after the owner-turn prompt-topology census (`9b267f8`), the
`owner_reply` producer classification (`7e7f142`) and producer identity going live
(`e4f2da9`). Supersedes the earlier draft `8856f05`, which was written against a
topology since proven wrong.

## Claim

> Every owner-turn stage that can choose present-turn action, and every owner-turn
> stage that speaks about the present, receives the same canonical temporal
> proprioception packet, produced once for that turn.

Availability only. **Correct temporal reasoning remains unproven.**

## Coverage, by role and by proven live topology

| stage (producer_id) | coverage | why |
|---|---|---|
| `brain_loop.tool_planner` | **IN** | chooses present-turn action |
| `focused_cognition.synthesis` | **IN** | speaks about the present |
| `card_reply_classifier.pending_card_intent` | OUT | classifies one utterance against one pending card; neither chooses nor speaks, and no temporal fact enters its decision |
| `audit.self_claim` | OUT | post-hoc verifier of text already produced |
| `conversation_controller.next_step_proposer` | **known_conditional_unwired** | would choose an action, but zero production passes observed. Declared, not wired. |

## Checks

- **T1** exactly one `current_clock_fact()` read per owner turn.
- **T2** exactly one runtime-continuity summary per owner turn.
- **T3** one immutable packet built from those two facts.
- **T4** the packet's sha256 is recorded in the turn trace.
- **T5** `brain_loop.tool_planner` receives a wire-input component named
  `temporal_proprioception` carrying that exact hash.
- **T6** `focused_cognition.synthesis` receives the same component and hash.
- **T7** both consumers sit in the same owner episode/turn.
- **T8** neither consumer performs a second clock or runtime read.
- **T9** the card classifier and the self-claim audit do not receive the packet.
- **T10** `conversation_controller.next_step_proposer` is declared
  `known_conditional_unwired` in the coverage record and is not wired.
- **T11** legacy `sys_prompt` is untouched.
- **T12** the autonomous cycle's KV-stable system message stays byte-identical.
- **T13** the packet carries local time, date, timezone, UTC offset, UTC timestamp and
  provenance, plus the exact runtime-continuity summary the trace already records.
- **T14** no temporal fact is inferred from history timestamps while the canonical clock
  fact exists.
- **T15** model-visible bytes change only by the new packet, and only on the two
  intended consumers.

## Mechanism — a component that is verified, not asserted

`input_components` today is derived purely from the message list
(`_components_from_messages` → `msg{i}:{role}`), so a named component does not exist yet.

Adding one by producer declaration alone would record a *claim* that the packet was
embedded. Instead the declared artifact is **verified by containment at record time**:
`record_pass` checks the packet text is actually present in the assembled messages and
records the `temporal_proprioception` component **only if it is**. An absent component
therefore means the stage did not receive it — a falsifiable fact rather than a
producer's word.

That is the same lesson the census taught, applied to the instrument itself:

> Constructed context is not cognitive context. Only the artifact that crosses the
> model boundary counts as something Maez knew.

## Live closure

Requires, on one natural owner turn:

```
trace.temporal_proprioception.sha256                              = X
brain_loop.tool_planner       input_components[temporal_proprioception] = X
focused_cognition.synthesis   input_components[temporal_proprioception] = X
```

with the trace independently retaining the clock fact and runtime-continuity summary
that produced X. Then:

> **Shared temporal proprioception — LIVE CLOSED for the proven owner-turn planner and
> focused-synthesis paths.** Acting and speaking cognition receive the same canonical
> facts of "now" and runtime continuity. Correct temporal reasoning remains unproven.
> The dormant `conversation_controller.next_step_proposer` remains outside witnessed
> coverage.

Then Stage-2 Epoch 6 from zero.

## Held

Historical passes with an empty `producer_id` stay untouched.

> Absence of provenance in historical data should remain visible as absence, not be
> repaired by retroactive certainty.

No mass migration of the remaining `datetime.now()` sites; they are classified first.
No instruction telling Maez to know or state the time.


---

## LIVE WITNESS — SATISFIED

Natural owner turn 2026-09-02T21:19:04Z (16:19 CDT), trace `96bea37c0f8f`, owner:
*"What's up?"*. No turn was manufactured.

```
trace.temporal_proprioception.sha256                       = a52bff3a02778201b4ed5e4812b02178
brain_loop.tool_planner       temporal_proprioception      = a52bff3a…  verified,
                                                             occurrences=1, msg0:system, span=(81,803)
focused_cognition.synthesis   temporal_proprioception      = a52bff3a…  verified,
                                                             occurrences=1, msg0:system, span=(0,722)
episode update:259480325 (owner_turn), both passes
no other producer carries the packet
```

The clock fact retained in the trace reads *Wednesday, September 2, 2026 at 04:19 PM*,
and the runtime-continuity summary reads coverage `exact`.

All fifteen checks pass: T1-T3 and T8-T15 structurally (11 tests), T4-T7 and T9 on this
turn.

> **Shared temporal proprioception — LIVE CLOSED for the proven owner-turn planner and
> focused-synthesis paths.** Acting and speaking cognition receive the same canonical
> facts of "now" and runtime continuity. **Correct temporal reasoning remains
> unproven.** The dormant `conversation_controller.next_step_proposer` remains outside
> witnessed coverage as a known conditional consumer.

The component is proven by ADDRESS, not by presence: unique occurrence, containing
message identified and hashed, exact byte span recorded. Zero matches would have read
absent; two would have been refused as ambiguous rather than guessed.
