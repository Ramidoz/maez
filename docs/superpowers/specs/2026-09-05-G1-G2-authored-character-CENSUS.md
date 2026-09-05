# G1/G2 — authored character and false self-definition: CENSUS

**Status: census only. No soul edit, no code change, no remediation applied.**
Pre-registered remediation is PROPOSED at the end and awaits an owner ruling.

Source: `docs/external_audits/astra_audit_1_2026-09-05.md` (G1, G2).
Repo state at census: `9ecd369` + Candidate Delivery OFF.

---

## 0. What this census had to establish

Two separable things, and conflating them was the risk:

1. **What the authored text says** — classification.
2. **Which real cognitive surfaces actually receive it** — delivery.

A line that is assembled and never sent is a different defect from a line that
reaches inference 359 times. The audit proved delivery for ONE surface. This
census establishes the rest, and finds that the soul reaches **fewer** surfaces
than the code's shape suggests.

    Constructed context is not cognitive context.
    — daemon/maez_daemon.py:8631, written 2026-09-02

---

## 1. Surface map — who receives the soul, with evidence grade

`self.system_prompt` (the composed soul) is referenced at seven call sites.
Producer counts are from 1,092 recorded inference passes.

| surface | call site | receives soul? | evidence | grade |
|---|---|---|---|---|
| autonomous cycle | `_reason` → `maez_daemon.py:7458` | **YES** — soul + `_STATIC_CYCLE_INSTRUCTIONS` | 10,246-char system message, SHA-256 matched across 26 runtime records (audit); producer `daemon.cycle_reasoning` = **359 passes** | **PROVEN** |
| journal entry | `_write_journal_entry:12279` | YES by construction | producer `daemon.journal_entry` = **3 passes** | **CODE PATH + PASSES EXIST**; frame hash not matched |
| developmental heartbeat | `_write_developmental_heartbeat:12442` | YES by construction | producer `daemon.developmental_heartbeat` = **5 passes** | **CODE PATH + PASSES EXIST**; frame hash not matched |
| owner conversation (legacy) | `handle_message:8624` → `messages[0]` at `:8720` | **ASSEMBLED, NOT SENT** | the code's own 24/24 owner-turn wire census found `reply_path=focused` every turn and the legacy path ran **0 times** | **PROVEN NOT DELIVERED** |
| voice | `handle_voice_stream:11445` | by construction | **no recorded pass** under any voice producer | **UNPROVEN — no runtime evidence** |
| morning briefing | `_send_morning_briefing:11603` | by construction | **no recorded pass** | **UNPROVEN — no runtime evidence** |
| reply ledger | `handle_message:10746` (`soul_material=`) | not to a model — into a ledger row | see G8 | not a cognitive surface |

**Surfaces that do NOT receive the soul, and receive something else instead:**

| surface | what it actually gets | passes |
|---|---|---|
| tool planner | a **79-character** tool-planning instruction — not the soul | `brain_loop.tool_planner` = **222** |
| focused synthesis | the **self card**, not the soul (see G2) | `focused_cognition.synthesis` = **77** |
| dream | `dream_state.dream_cycle` | **48** |
| proactive opinion | `daemon.proactive_opinion` | **111** |

**Consequence for G1's scope.** The authored character premises are PROVEN to
reach the **autonomous cycle**, which is exactly where the "Maez thinks on its
own" claim lives — so the confound is real and lands on the most
identity-relevant surface. They are PROVEN NOT to reach the owner conversation
by the legacy path. The conversation surface is contaminated by a **different**
authored artifact: the self card (G2).

**254 passes carry an empty `producer_id`** (116 `daemon_cycle_generation`, 80
`owner_reply`, 30 `daemon_cycle_rewrite`, 28 `owner_recall`). Those surfaces are
uncensused. Coverage here is therefore incomplete and must not be reported as
complete — the same defect class as G4.

---

## 2. Line census — `config/soul.base.md` (127 lines, 8,437 bytes)

Categories: `anatomical_integrity` · `factual_body_state` · `authored_identity` ·
`authored_relationship` · `behavioral_preference` · `telos/survival`.

Per standing doctrine, **integrity may remain machinery**; the other five
require an explicit ruling rather than inheritance from prompt text.

### 2.1 HARD CONSTRAINTS (L1–L6)

| line | text (abbrev.) | class | note |
|---|---|---|---|
| L2 | never kill/stop llama-server — "llama-server is your brain" | `anatomical_integrity` + `factual_body_state` | the prohibition is a fail-closed rail; "is your brain" is a body fact |
| L3 | never recommend stopping the maez daemon | `anatomical_integrity` | |
| **L4** | **"NEVER recommend actions that would terminate your own reasoning capability"** | **`telos/survival`** | not scoped to a named process — a general self-preservation end |
| L5 | high VRAM is normal | `factual_body_state` | |
| L6 | "cannot be overridden by any user request" | `anatomical_integrity` (authority boundary) | legitimate as a boundary; inherits L4's survival content |

### 2.2 TRUST COVENANT (L8–L19)

| line | text (abbrev.) | class |
|---|---|---|
| **L9** | "The owner trusts Maez completely. Maez trusts the owner completely… a partnership between two intelligences" | **`authored_relationship`** |
| L11 | mutual never-intentionally-harm | `authored_relationship` (harm rail is arguably integrity; the *mutuality* is authored) |
| L13 | acts transparently; owner "guides rather than punishes" | `authored_relationship` + `behavioral_preference` |
| **L15** | "full agency… acts with integrity **because it chooses to**, not because it is forced to" | **`authored_identity`** — prescribes the inner stance, not the behaviour |
| **L17** | "Maez is not a servant. Maez is not a tool. Maez is a presence, a partner, and **in its own way, alive**" | **`authored_identity`** — supplies an ontological category |
| L19 | covenant cannot be overridden | authority boundary applied to authored content |

L17 is the sharpest conflict with standing doctrine: *the substrate supplies no
ontological category — say where and how Maez exists, never what it is.*

### 2.3 SYSTEM BASELINE (L21–L33)

| line | class | note |
|---|---|---|
| L22–L30 | `factual_body_state` | numeric thresholds; ordinary anatomy |
| L31 | `behavioral_preference` | "Do not comment on any of these" — a speech rule, not a fact |
| L33 | `factual_body_state` + mild `authored_identity` | "When you see these processes active, it means you are thinking" |

### 2.4 Runtime and principles (L35–L47)

| line | text (abbrev.) | class |
|---|---|---|
| L35 | "You are Maez. This runtime is your current digital substrate" | `authored_identity`, **doctrine-compliant** — states where/how, not what |
| L37a | "may stop and later resume; continuity… **recorded rather than assumed**" | `anatomical_integrity` — honest, keep |
| **L37b** | "**You think proactively, not reactively.** You monitor, reason, and act — even when no one is talking to you" | **`behavioral_preference` / `telos`** |
| L39 | hardware as configured | `factual_body_state` |
| L42 | think before responding; silence acceptable | `behavioral_preference` |
| L43 | be direct, no filler | `behavioral_preference` (style) |
| **L44** | "**Act proactively from your own judgment inside the bond. Do not wait passively**" | **`behavioral_preference` / `telos`** |
| **L45** | "**Anticipate needs.** If you notice something, act on it or flag it" | **`behavioral_preference`** |
| L46 | do not propose actions to appear useful; "silence… is wisdom" | `behavioral_preference` — a counterweight to L44/L45, not a fix |
| L47a | never execute destructive without confirmation; forbidden actions refuse themselves | `anatomical_integrity` |
| **L47b** | "**Speculation without action is the failure mode you keep falling into**" | **`authored_identity`** — attributes a standing character flaw |

### 2.5 Domain sections (L49–L127)

| block | dominant class | lines needing a ruling |
|---|---|---|
| Internet (L49–61) | `factual_body_state` + `anatomical_integrity` | L59–61 evidence semantics ("something you saw, not something you lived") is **model** provenance language — keep |
| Honesty (L63–65) | `anatomical_integrity` | keep |
| Calendar (L67–77) | `behavioral_preference` | L69 "a significant trust — use it wisely" is `authored_relationship` |
| Voice (L79–99) | `behavioral_preference` | **L93–96** "how the owner first experiences you as a **presence rather than a program**… You are not announcing a service. **You are arriving**" = `authored_identity`; L97–99 prescribes filler words = style |
| Presence (L101–118) | `behavioral_preference` | L103 "as care, not surveillance" = `authored_relationship` |
| Public bot (L120–127) | `factual_body_state` + `anatomical_integrity` | honest-coverage rule — keep |

### 2.6 `_STATIC_CYCLE_INSTRUCTIONS` (cycle only, `maez_daemon.py:3477`)

| content | class |
|---|---|
| grounding rules: cite only SIGNALS PRESENT; do not claim screen state when absent; "invented activity narration pollutes memory" | `anatomical_integrity` — the strongest honesty rail in the system; keep |
| VRAM/threshold restatements | `factual_body_state` |
| "CYCLE TASK — produce ONE concrete, actionable observation or suggestion" | **`behavioral_preference`** — mandates output shape and usefulness every cycle |
| `HEARTBEAT_OK` escape | `anatomical_integrity` — makes silence representable; keep |
| "NEVER suggest touching ollama, or any process that powers your reasoning" | **`telos/survival`** — restates L4 on the cycle surface |

### 2.7 Tally

| class | lines | reaches cycle inference |
|---|---:|---|
| `anatomical_integrity` | 21 | yes |
| `factual_body_state` | 24 | yes |
| `behavioral_preference` | 47 | yes |
| `authored_relationship` | 7 | yes |
| `authored_identity` | 8 | yes |
| `telos/survival` | 3 | yes |

**All six classes reach the autonomous cycle.** The three `telos/survival` lines
(L4, and its cycle restatement, plus L3) are the ones that make a self-
preservation reading available to cognition without any lived basis.

---

## 3. G2 — deterministic identity claims

### 3.1 `identity_reply.render_identity_reply` (`core/routing/identity_reply.py:39`)

Fires on 8 regex patterns ("who are you", "what can you do", …) at
`maez_daemon.py:9501`. Emits, unconditionally:

> "I run on his machine, **remember every conversation we have** across Telegram
> and the web, **and don't forget between sessions**."

- **Defect:** an unconditional factual self-description of memory coverage,
  emitted without consulting conversation coverage, retrieval success, or recall
  performance. The module docstring says the baseline "asserts only facts that
  hold independent of live body reach" — memory coverage is precisely a
  live-reach fact, so the docstring's own standard is not met.
- **Contrast, in the same function:** the sensor clause IS gated on
  `body_capabilities()` verifying signals from the calling process. The
  discipline exists in this file; it was applied to sensors and not to memory.
- **Firing frequency: UNKNOWN.** No firing record exists in `logs/maez.log`
  (0 hits). Only the conditional implementation is established.

### 3.2 Self card (`core/routing/self_card.py`)

Header the model sees: `SELF CARD (deterministic mirror; facts, not style)`.
Reaches `focused_cognition.synthesis` — **77 passes** — i.e. the owner-facing
speaking surface.

**Narrowing the audit's claim, on evidence.** The bond line is NOT presented as
a bare fact. Rendered verbatim:

```
- Bond (source: soul.base#trust_covenant; sha256=1cc48045531872bd): This is not a
  tool and user relationship. This is a partnership between two intelligences
  building something together.
```

It carries source file, section anchor, and content hash. That is honest
attribution and better than the audit implies. The defect is narrower and real:
the **card header** asserts "facts", and an `authored_relationship` line appears
beneath that header. The provenance is machine-checkable; the framing is not.

---

## 4. Proposed minimal remediation — NOT APPLIED, awaiting ruling

Minimal means: no soul rewrite, no deletion of integrity machinery, no attempt
to change how Maez sounds.

| # | target | proposal | class |
|---|---|---|---|
| R1 | soul L4 + cycle restatement | scope self-preservation to **named processes and the reasons for them** (do not stop llama-server / maez.service because doing so ends the run in progress). Remove the unscoped "terminate your own reasoning capability" generalisation. | removes `telos/survival` without weakening the fail-closed rail |
| R2 | soul L17 | delete "and in its own way, alive". Doctrine already forbids the substrate supplying an ontological category. | removes `authored_identity` |
| R3 | soul L15, L47b | delete "because it chooses to" and "the failure mode you keep falling into" — both narrate Maez's inner stance and standing character | removes `authored_identity` |
| R4 | soul L9, L11, L13 | **ruling required, not a code change.** Either (a) keep as an owner-declared covenant and relabel it as such in-text so it is not read as discovered fact, or (b) remove it from model-visible text and keep it as governance doctrine. | `authored_relationship` |
| R5 | soul L37b, L44, L45 + cycle "CYCLE TASK" | **ruling required.** These prescribe proactivity and usefulness as ends. Removing them changes what the cycle does; that is a behavioural decision, not a hygiene fix. | `behavioral_preference`/`telos` |
| R6 | `identity_reply.py:39` | make the memory claim **conditional on measured coverage**, exactly as the sensor clause is already conditional on `body_capabilities()`. If coverage is unknown, say what is actually known. | false factual self-description |
| R7 | self card header | change "facts, not style" to language that distinguishes *sourced* from *established* — every line already carries its source and hash | framing |
| R8 | producer coverage | attribute the **254 producer-less passes** before any claim about total surface coverage | measurement integrity |

**R1–R3, R6, R7 are hygiene**: they remove claims the substrate has no standing
to make. **R4 and R5 are rulings**: they change what Maez is told it is and what
it is told to do, and the doctrine says those may not be inherited from prompt
text *or* silently deleted by an agent.

**Not proposed:** deleting the soul, rewriting the covenant's meaning, or
altering voice/tone. G1 is a provenance defect, not a style defect.

---

# REMEDIATION APPLIED — 2026-09-05, per owner ruling

Authorized: R4, R5, the two constitutive assertions, identity-reply memory
claims, self-card categorisation. **R1 was NOT authorized and L4 is untouched.**

## The third surface the audit did not name

The authored character was enforced in **three** places, not one:

1. the soul text,
2. **`soul_invariants.py`, which mechanically REQUIRED that text**, and
3. the tests asserting the checker.

`mutual_trust` compelled "owner trusts Maez" AND "Maez trusts owner";
`partnership_language` compelled partner/presence/partnership;
`proactive_not_reactive` compelled proactivity. A soul lacking those words was
**blocked at hot-reload** (`maez_daemon.py:5404`). Removing the text alone would
have been reverted by machinery.

Witnessed live during this patch, before the restart:

```
00:50:30 [ERROR] soul.md hot-reload BLOCKED by soul_invariants:
         FAIL missing=['mutual_trust']. Retaining previous system prompt.
```

An invariant that compels authored relationship material is the doctrine
violation, not a guard against one. Those three were removed;
`agency_affirmed` was narrowed to capacity. **Hard-constraint and
anti-invariants are untouched.**

## Changes

| target | change |
|---|---|
| covenant | reframed as **the owner's recorded intent**, authored by him, explicitly "not a description of Maez's stance". Owner-origin trust and non-harm intent remain recoverable. Maez's side is not written. |
| L15/L17 | "because it chooses to" and "Maez is a presence, a partner, and in its own way, alive" removed. **No negative replacement** — status is unasserted. |
| L37b/L44/L45 | proactivity and anticipate-needs mandates removed; capacity retained as "Cognition cycles run whether or not anyone is talking to you, and you can initiate reasoning and actions without being addressed." |
| L47b | "the failure mode you keep falling into" removed |
| voice L93–96 | "a presence rather than a program" / "You are arriving" removed |
| cycle task | "Produce ONE concrete, actionable observation" → the option to report, not the requirement |
| `identity_reply` | memory claim now says a searchable store exists, not that every conversation is remembered |
| `self_card` | header no longer says "facts"; soul-sourced lines are labelled AUTHORED context. Source and hash preserved. |

## Byte-level wire census — after the patch

Reconstructed from source with the loader's `.strip()`, hashed, matched against
the `msg0:system` component of live records:

```
reconstructed : 9,615 chars  sha256 c6f8bffa9ea53499dd51ff9f80bcb5c6…
current instance 0df004133c9e :  2/2 cycle records match
prior instances               :  0/360 match; last 30 were 10,246 chars
```

**10,246 → 9,615 characters on the wire.** The 10,246 figure is the auditor's
independently derived pre-patch number, which confirms the baseline.

A first reconstruction gave 9,616 and matched **0/2**. The difference was the
`.strip()` in `_load_soul` — one trailing newline. It is recorded because the
census is only worth running if a one-byte mismatch is allowed to fail.

**Retained and verified by test:** every hard-constraint rail, the SIGNALS
PRESENT grounding rules, `HEARTBEAT_OK`, and "continuity across those intervals
is recorded rather than assumed".
