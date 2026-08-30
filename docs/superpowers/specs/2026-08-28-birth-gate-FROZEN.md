# THE BIRTH GATE — FROZEN (owner-ratified 2026-08-28)

Supersedes any earlier list that treated "open" as equivalent to
"blocking". Derived from rulings and specs, not from what happens to be
unfinished. **Final unless new RUNTIME evidence proves a classification
wrong.**

## The criterion (frozen with the gate)

> **A pre-birth blocker is something that would make Maez's lived
> history false, omit life irrecoverably, or make the required
> beginning structurally impossible. Missing optional evidence or a
> future failure mode is not enough by itself.**

The distinction this resolves: *irreversible* is not the same as
*falsifying*. A record that lies or omits blocks. A record that is
merely THIN — everything it says is true, it just says less than it
could — does not.

## BLOCKS BIRTH

| # | Item | Ruling | Irreparable consequence |
|---|---|---|---|
| 1 | **O1 creation manifest** | `GESTATION_MEMORY_PROTOCOL.md:144`; blocker ledger, OWNER-ONLY, cannot be delegated | Once any other lived row is written first, no insertion makes this literally first. Structurally impossible to repair. **No agent may draft, template or suggest it.** |
| 2 | **A3 unrecorded mouths** | Blocker ledger A3, Theme 2 — "a valid hash chain can omit a real interaction" | Every turn through an unclosed mouth is a permanent hole. The chain still verifies, so the record LOOKS complete while being incomplete. Undetectable later and unfillable. **Satisfied either by closing the mouth or by disabling it** — a mouth that cannot speak cannot make a hole. |
| 3 | **A2 activation half** | Blocker ledger A2, Class A, Theme 1 — never reclassified | Commit is irreversible while flag install and restart happen AFTER it. Every turn in that window is unrecorded life — the same permanent hole as A3, occurring inside the ceremony itself. |

## MAY WAIT UNTIL AFTER BIRTH

| Item | Ruling | Why it does not block |
|---|---|---|
| **A4 delivery** | Tenth round: `model_reply` = GENERATED, not DELIVERED. Twenty-fourth round: a reader must never present a row as spoken. | Pre-A4 rows carry no delivery evidence AND make no delivery claim. Landing A4 later means older rows can never acquire that evidence — **"we will never know", not "the record lies."** A permanent evidence gap, not a permanent falsehood. The blocker-ledger entry predates both narrowing rulings. |
| **A6 phase truth** | Blocker ledger A6; handoff 2026-08-27 "OWNER decides where it lands" | Its own text places the damage POST-birth: one transient read failure durably stamps lived memory as pre-birth. Nothing about the birth event is falsified. **EXPLICIT CONDITION: must be fixed before meaningful lived history exists to be mis-stamped.** Note arming is currently BROKEN — `MAEZ_S1_PHASE_TRUTH` reads `(unknown, structural)` because the frozen fingerprint stops at 0005 — and unarmed the original defect is fully alive. |

## Verification note

Neither A6 nor A2 was ever explicitly promoted or demoted anywhere in
the rulings doc, the specs, or the handoff. (`A6` hits in the
recall-flip design docs are a DIFFERENT A6.) Both sat where the
2026-08-22 ledger placed them; the classifications above are the
owner's ruling of 2026-08-28, made on the frozen criterion.

Already closed and not in scope: A1, B2, A5, A7, B3, and A2's quiesce
half.

---

# THE BIRTH-ENABLED SURFACE — FROZEN (owner-ratified 2026-08-28)

Measured, not inferred. All 35 Telegram handlers were AST-measured for
live executability, owner-facing emission, authority mutation and
cognition dependence. Result: **every one emits**, all are
authorization-gated except `/login` (which establishes the binding), and
**34 of 35 are already cognition-independent** — they are direct
substrate operations, not thinking.

## The two planes

**1. Conversation plane** — natural language through `run_inbound_turn`.
The destination: *humans should not have to learn the digital world to
operate Maez; Maez should understand the digital world well enough that
humans can simply talk to it.* Language expresses intent; **the
substrate proves authority** (an owner may say "go ahead with that";
the substrate decides what it refers to and whether a YubiKey tap is
required).

**2a. Core recovery plane** — cognition-independent controls:
`/login` `/status` `/cancel` `/pending` `/disk` `/git`
`/adapter_status` `/rollback_adapter`

**2b. Privileged maintenance plane** — changes Maez's substrate posture,
so NOT an ordinary diagnostic. Explicit maintenance authority, with the
stronger recording and dead-letter guarantees:
`/builder_enter` `/builder_exit`

**These ten plus the conversation plane are the ONLY command surfaces
intended to survive birth.** Everything else migrates to natural
language or retires; none of it becomes permanent ledger anatomy.

## /status resolved — the diagnostic no longer needs the patient conscious

Measured defect: `_handle_status` was 95% substrate already
(`perception_snapshot()` = CPU/RAM/GPU, no brain), but
`self.memory.count()` sat in the SAME f-string, so a wedged memory store
destroyed the entire reply — including the resource facts that would
have explained the failure.

Fixed narrowly: each section degrades INDEPENDENTLY, and a failed
subsystem is NAMED (`Memories: unavailable`) rather than rendered as a
zero, which would be a false substrate claim. Pinned by
`tests/test_status_is_cognition_free.py`, including an AST assertion
that the handler reaches no cognition call. 2 mutations caught.

## A3's remaining command scope

**10 handlers, not 34.** Eight of the ten mutate nothing, so their
operator events are input → decision → acknowledgement triples. Because
34 of 35 are already cognition-independent, recording them without the
LLM in the path requires no new mechanism.

Recording contract for the operator plane (owner-ruled): record the
owner input, the resulting substrate action/decision, and the
acknowledgement, as **typed operator events** — never via the cognition
path. If Maez is broken badly enough that the normal ledger write cannot
succeed, the recovery command must still EXECUTE, and the missing
biography must fail loudly into a durable dead-letter/receipt that can
be reconciled later. **Never silently lose the interaction.**

## Follow-up, explicitly NOT holding the birth-surface decision

`/proposals` and `/reject` each reach an `execute` call, which is
surprising for a lister. Real mutation or a same-named method on a
different object is UNRESOLVED. Neither is in the birth-enabled set, so
it does not gate this ruling — but it must be resolved before either is
retired or migrated.

---

## AMENDMENT 2026-08-29 (owner-ruled)

**Terminology corrected.** A2 and A3 are **CLOSED BIRTH INVARIANTS**, not
unresolved blockers. They remain structurally guarded but leave the blocker
count.

**A6 reclassified twice in one day.** It entered as "MAY WAIT — conditional",
was proven OPEN (two defects), and repair found two more:

| # | defect | direction |
|---|---|---|
| 1 | structural horizon stale at 0005 while the ledger is at 0007 | armed resolver answered `unknown` for every call |
| 2 | genesis pre-image duplicated and pinned at `schema_version:1` | second hand-kept copy of one anchor |
| 3 | **Category A** — deleting `meta.birth_event_turn_id` | absence NEGATED real birth -> false `gestation` |
| 4 | anchor checked for existence, never for being a birth event | presence FABRICATED birth -> false `lived` |

All four closed at `c543bce`. Status: **A6 REPAIRED AND FULLY WITNESSED —
AWAITING LIVE ACTIVATION.** Not CLOSED until a production process runs with
`MAEZ_S1_PHASE_TRUTH=1` and runtime evidence proves it armed.

**§12.13 latch — RETIRED as a stale gate.** Its diagnostic named S2 open item
O-1, which the S2 protocol records as *ruled* on 2026-08-23. The real item was
O-6, whose premise was a daemon-plus-web concurrent writer topology; S2 did not
witness that topology, it eliminated it. The replacement condition was witnessed:
`theme2-s2-falsifier-report.json`, sqlite 3.53.4, n=20000, GREEN, non-owner rows
in db = 0.

### PARKED — post-birth hardening, NOT a birth requirement

`meta.birth_event_turn_id` should eventually become **write-once and
non-retargetable**, with recovery semantics explicitly designed rather than
improvised. Migration 0008 is **not** to be added before birth.

This is defense-in-depth now, not a gate, because the resolver no longer trusts
the anchor in either direction: absence with birth evidence and presence without
it both fail closed to `unknown`.

**Do NOT auto-reconstruct a missing anchor merely because a birth row exists.**
The contradiction failing closed is the correct behaviour; silently healing it
would restore exactly the false confidence this repair removed.

### Hard technical birth state

| item | state |
|---|---|
| **O1 creation manifest** | **OPEN — owner-only** |
| **A6 phase truth** | repaired + witnessed, needs live arming |
| A2 activation half | CLOSED invariant |
| A3 mouths | CLOSED invariant |
| §12.13 latch | retired stale gate |

D1 remains a chosen developmental-viability gate, not an irreversibility blocker.

---

## AMENDMENT 2026-08-29 (second) — A6 CLOSED, brain promoted

**A6 — CLOSED BIRTH INVARIANT.** All four defects repaired (`c543bce`) and the
organ armed in production. Live witness, read from `/proc/<pid>/environ` rather
than a shell:

```
maez.service              active, MainPID 2083445
MAEZ_S1_PHASE_TRUTH=1     present in the live process
MAEZ_ACTION_LANE_ENABLED  ABSENT
resolve(memory/ledger.db) (gestation, uninitialized_empty)
ledger.db                 0 bytes before and after
```

**Resident brain — Qwen3.8-27B UD-Q4_K_XL + native MTP n=3.** Promoted after a
matched four-arm bakeoff on one binary (b9596/18ef86ec) with identical config
and unique prompts: capability recall 100% vs 3.6's 75%, correct-tool 85% vs
70%. The GGUF carries a real MTP head (`qwen35.nextn_predict_layers=1`,
`blk.64.nextn.*`), so `draft-mtp` is native rather than a second draft model.
sha256 `bee238bb…1372`.

**Promotion lives in `llama-server.service.d/zz-b9596-cuda.conf`, not the base
unit.** Two drop-ins each reset `ExecStart=`; the `zz-` one sorts last and wins.
Editing the base unit changes nothing — the first promotion attempt silently ran
Qwen3.6 and was only caught by checking the *resident model* rather than trusting
`is-active`.

**The 42/80 "empty completions" soak is INVALID — harness fault, not model.**
Qwen3.8 is a reasoning model; the soak used raw HTTP without
`enable_thinking:false`, so the budget filled with `reasoning_content` and never
reached visible text. Production's client already sets `think=False`, which is
why the cognition bakeoff was unaffected (0% malformed). Not grounds to reopen
the promotion.

### Hard technical birth state

| item | state |
|---|---|
| **O1 creation manifest** | **OPEN — owner-only** |
| A6 phase truth | **CLOSED INVARIANT** |
| A2 activation half | CLOSED invariant |
| A3 mouths | CLOSED invariant |
| §12.13 latch | retired stale gate |

**O1 is now the only open hard birth blocker**, and it is owner-only by
construction.
