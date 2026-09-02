# `owner_reply` producers — classification

Read-only, from the wire. Ordered before pre-registration so transport is designed
against the real topology. Evidence:
`docs/superpowers/witness/evidence/2026-09-02-owner-turn-prompt-topology/`

## The premise was wrong, and that is the finding

I flagged `conversation_controller.py:1279` as a possible second planner. It is
**dormant** — its fingerprint (temp 0.2 / num_predict 120) appears in **zero** of 80
recorded `owner_reply` passes. Meanwhile a producer I had not noticed accounts for 15
of them.

`owner_reply` is not a planner identity. It is a **gateway priority/routing label with
17 code sites**.

## Who actually produces `owner_reply` (80 passes)

| producer | fingerprint (temp / max_tok / sys chars) | passes | what it does |
|---|---|---|---|
| `brain_loop.py:2897` | 0.15 / 512 / 79 or 246 (both EXACT) | **63** | emits `TOOL_CALL` lines — the real planner |
| `card_reply_classifier.py:561` | 0.0 / 120 / **719 exact** | **15** | classifies owner intent toward a pending approval card |
| `audit.py:202` | 0.0 / 350 / 2450 | 1 | self-claim audit |
| `audit.py:353` | 0.0 / 700 / 4265 | 1 | self-claim audit |
| `conversation_controller.py:1279` | 0.2 / 120 | **0** | next-step shell-command proposer |

Producers were separated by sampling fingerprint and byte-exact system-prompt length —
`card_reply_classifier._LLM_SYSTEM` is exactly 719 characters, matching all 15 passes.

## Classification

**C — DIFFERENT COGNITIVE STAGES SHARING AN OVERLOADED LABEL**, with
`conversation_controller.py:1279` specifically **D — DORMANT** (bounded by the
observation window; its exploratory-probe trigger may simply not have occurred).

## Coverage, defined by role rather than filename

> Every live inference stage that can choose present-turn action receives the same
> canonical temporal-proprioception packet. Every live synthesis stage that speaks
> about the present receives that same packet.

| stage | in scope? | why |
|---|---|---|
| `brain_loop` planner | **YES** | chooses present-turn action (tool calls) |
| focused synthesis (`owner_recall`) | **YES** | speaks about the present; already receives runtime continuity via `body_evidence` |
| `card_reply_classifier` | **NO** | classifies one utterance against one pending card. It can gate whether an already-proposed action proceeds, but it neither chooses an action nor speaks. Its decision has no temporal input. Recorded with reason, not silently excluded. |
| self-claim audit | **NO** | post-hoc verifier of text already produced; neither chooses nor speaks as Maez |
| `conversation_controller` next-step proposer | **CONDITIONAL** | it *would* choose a present-turn action (a shell command). Dormant, so it is a **known future consumer**, recorded rather than wired blind. If it ever fires it is in scope. |

## A Cognitive Ancestry Phase 1 gap, recorded

Passes record `purpose`, `model_served`, `sampling`, component hashes and episode — but
**not the producing module or call site**. Five stages collapse under `owner_reply`, and
I could only separate them by sampling fingerprint and an exact system-prompt length.
That is inference, not identity: two producers sharing sampling and system size would be
indistinguishable.

The owner's question — "can cognitive ancestry distinguish the two today by
producer/module/episode?" — answers **no**. Recorded as a gap; no change proposed here.

## Consequence for the transport

There are **two** proven consumers, not one. The daemon must still produce **one**
turn-scoped temporal packet — immutable and hashable — and hand the same artifact to
both, never two independent clock reads. The packet must reach `brain_loop`'s real
planner input, not `sys_prompt`.
