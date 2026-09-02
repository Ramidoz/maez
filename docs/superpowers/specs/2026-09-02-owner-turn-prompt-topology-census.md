# Owner-turn prompt topology — read-only census

Run 2026-09-02 before any temporal-transport work, from the model wire
(`inference_passes.jsonl` component labels, sizes and hashes) rather than from Python
variables. Evidence: `docs/superpowers/witness/evidence/2026-09-02-owner-turn-prompt-topology/`

> Constructed context is not cognitive context. Only the artifact that crosses the
> model boundary counts as something Maez knew.

## What actually crosses the boundary on an owner turn

**24 of 24 owner turns took `reply_path=focused`. Zero legacy.** Every turn produced:

| pass | purpose | msg0:system | msg1:user | built by |
|---|---|---|---|---|
| planner | `owner_reply` | **79 chars** (23/24 turns) | up to 25,202 | `core/brain/brain_loop.py:2877-2890` |
| synthesis | `owner_recall` | 1,632–15,771 | 209–7,580 | `focused_cognition._full_focused_system_prompt` / `_lean_system_prompt` |

The planner's system message is the tool-planning instruction:

> "You are Maez planning tool use. Emit ONE TOOL_CALL line per turn or write DONE."

and its user message is `convo = "\n\n".join(history)`. `brain_loop.py` contains **no
reference to runtime_presence** and receives no system prompt from the daemon.

One turn (19:47:34) showed a 4,265-char `owner_reply` system — a second producer of
that purpose exists (`conversation_controller.py:1279`). Noted, not yet traced.

## `sys_prompt` is a legacy-owner-path composite

Constructed at `daemon/maez_daemon.py:8478` and grown at `:8509` (runtime-continuity
block), `:8517` (capability registry), `:8525`, `:8529`. It has exactly **one** model
consumer — `messages[0]` at `:8540`, the legacy path — plus `system_part_capture`,
which is telemetry.

The legacy path **did not run once in 24 owner turns**. `sys_prompt` is assembled every
turn, exceeds 10k characters, and reaches no model. Size settles it: no `owner_reply`
system exceeded 4,265, and the `owner_recall` systems vary tenfold with working-set
size, which is `focused_cognition`'s signature and not a near-constant soul composite.

**Not deleted, not fed to the planner.** Feeding the whole composite into `brain_loop`
would expose soul text, legacy instructions and capability material to a planner never
designed to see them.

## So how does anything reach cognition?

- **Runtime continuity → synthesis**: not through `sys_prompt` at all. `:8932` prepends
  `_runtime_presence_block` to `_body_evidence_block` and passes it as `body_evidence=`
  to `focused_synthesize`. That route is live and is what R10 witnessed.
- **Runtime continuity → planner**: nothing. The acting part does not know whether it
  was running.
- **Soul → cognition**: only through the **self-card projection**
  (`core/routing/self_card.py`, `voice_card_text = card.text` at
  `focused_cognition.py:1928`). `focused_cognition` never loads the soul;
  `current_soul()` feeds only `self.system_prompt` (dead here) and brain-audition.

## Architectural finding, recorded not solved

**Most of `soul.md` is effectively legacy-only on focused turns.** What reaches Maez is
a handful of self-card lines projected from it, not the document. This is a separate
question from temporal proprioception and is **not** to be solved by stuffing the soul
into the self-card. Recorded here so it is not rediscovered as a surprise.

## Corrections this census forces

1. `runtime_presence`'s daemon comment — "Runtime presence reaches the PLANNER here …
   the identical block in both, so the acting part and the speaking part cannot
   disagree" — is false on the live focused path. Corrected in code.
2. **Owner-gap continuity — LIVE CLOSED for durable history → summary → focused
   synthesis. Planner parity was not established and remains open.**
3. The self-ontology closure understated itself: the base-soul category was removed, but
   the focused self-card projection stayed categorical because its extractor fell
   through to a hardcoded fallback. Fixed in `343aef4`.
