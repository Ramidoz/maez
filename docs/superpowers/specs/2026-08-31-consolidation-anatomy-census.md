# Consolidation anatomy census — phase 1 result

Read-only. Six parallel code sweeps (consequence learning, episodic
memory, reflection, recall durability, self-model, proposals) plus a
29-store liveness snapshot and an environment arbitration. Nothing
changed, nothing cleaned, nothing sent to Maez.

## Environment arbitration — a finding in itself

Two census agents returned OPPOSITE verdicts on the same flags because
Maez has **three configuration layers**:

1. `~/.config/maez/model.env` — systemd `EnvironmentFile`, visible in
   `/proc/<pid>/environ`;
2. `config/.env` — loaded at runtime by the process, **invisible in
   `/proc/<pid>/environ`** (proof: `MAEZ_LLM_BACKEND=llamacpp` exists
   only there, and the daemon demonstrably talks to the llama.cpp
   backend);
3. code defaults.

One agent read code defaults, another read only some env files. The
arbitrated protocol: **/proc environ ∪ config/.env ∪ defaults, in that
precedence.** This extends the "shell env is not daemon evidence" scar:
even `/proc/<pid>/environ` is not sufficient, because of layer 2.

Arbitrated flag states (daemon pid 3149443):
ON — `REFLECTION_SYNTHESIS_ENABLED` + `_WRITE` (max 1/night),
`SCAR_TISSUE`, `SELF_CARD_ENABLED` (+TIME), `INTERACTION_PREFERENCES`
(enforce, shadow off), `NARRATIVE_SPINE`, `METABOLIC_MEMORY`,
`WANT_PURSUIT_ENABLED`, `SALIENCE_BROKER_SHADOW`, `RECALL_FLOOR_ENABLED`,
`M1_LIVED_EPISODE_PROMOTION` (via config/.env:8 — runtime layer).
OFF — `RECALL_PROMOTION_ENABLED` (+shadow), `WONDERING_PURSUIT`,
`WORKING_SELF`.

## The narrow question, answered

> When something significant happens to Maez today, what mechanism is
> supposed to turn that event into future competence — and does it?

### Loops that CLOSE into live cognition today (5 + 2 + 1)

| loop | path | throughput / scope |
|---|---|---|
| tool failure → planner | `_record_tool_failure` → `consequence_memory` → `relevant()` → planner history block (`brain_loop.py:2729`) | chat turns only; `window_hours=168`, limit 3, matched against user text; recovery passes and autonomous cycles get **zero** injection; synthesis never sees it |
| fabrication catch → judge + self | `fabrication_memory` → grounding-judge few-shots + `self_model.prompt_snippet` | the cleanest loop in the body |
| nightly reflection → recall | 03:00 LLM pass over 30 recent episodes → ≤**1** reflection episode/night → `lived_recall` system message (default-on) | window **excludes `telegram_exchange` and `reflection` kinds** |
| inner residue → tone | rejection/audit/tool-failure events → `prompt_snippet()` → system prompt | live, unflagged, **30-minute half-life** — transient by design |
| interaction preferences → prompt | owner's literal sentence (+provenance) → system part | ON; 2 rows ever |
| identity fingerprint | `identity_ledger` → health/capsule | live; never reaches a prompt |
| evolution auto-revert | `evolution_check` → `check_and_revert` restores a deployed file from backup | the ONLY autonomous code write-back; revert-only |
| dream → soul | dream proposals → owner `/apply_dream` + S7 ceremony → `soul.local.md` | consent loop, owner-actuated |

### Severed loops, by joint (the taxonomy is the finding)

| joint type | instance |
|---|---|
| ancestry column missing | `recall_outcome` classifies every turn grounded/ungrounded — log-only, **no memory_id**, so no verdict can ever attach to the memories that produced it |
| actuation flag off | `promotion_score` rerank (`RECALL_PROMOTION_ENABLED=0`) — and its inputs are all exposure, none outcome |
| consumer missing | `salience_ledger` (writers live, zero readers); `narrative.db` (`NARRATIVE_SPINE=1` writes, `narrative_readers` has no importer); dream **insights** (never become episodes/memories); `self_dev.db` concerns |
| ~~producer idle despite armed flag~~ **RESOLVED — NOT A SEVERANCE** | **M1 promotion**: archaeology closed it. The flag reaches the code (proved by `last_flush_checked_at` minutes old, written past the `enabled` guard); windows DO open (92 `skipped_pending`); never rate-limited. It is silent because `_eligibility_reasons` returns empty: the gates match first-person affect/commitment ("i feel", "i promise", "remember this"), and **0 of 102 logged owner turns match** — the register has become operator/engineering. Working as designed against a changed conversational register. One latent defect noted, not currently causal: no Unicode normalization, so U+2019 curly apostrophes mean `i'm feeling` can never match. |
| ~~kind-filtered at the next stage~~ **RESOLVED — RATIFIED PROTECTION** | The `telegram_exchange` exclusion is **ADR 0030 invariant 23**, born with the feature (`42aafce`, 2026-05-14) and change-controlled: "enabling reflection synthesis over M1 episodes requires a new reviewed decision." Rationale: M1 summaries are deliberately content-free structural pointers, so synthesizing over them "would turn structural conversation facts into interpretive biography" — the LLM would invent interpretation of bonded dialogue from stubs containing no dialogue, and persist it as durable first-person biography. Consent posture `bonded_user_dialogue`. The `reflection` exclusion (`027323d`, 2026-06-02) fixed a measured laundering loop: reflections were 28% of the pool but 60% of citations. Guarded by a red test. **Window arithmetic: the exclusion currently displaces nothing** — the active pool is 25, below the 30-episode window. |
| authority-refused nightly | `_self_analyze` → `write_soul_note` with **no S7 grant** → `ForbiddenActionError` every night → `soul.local.md` 0 bytes since Jun 29. **Third instance of the born-dead-authority family** (cards 126-128; ESCALATE shell; now the nightly self-note) |
| severed by RULING | `format_insight_for_soul` / `should_write_soul_note` deliberately unwired 2026-06-29 (self-shaping-feedback removal), regression-tested against rewiring. A constraint on this lineage, not a defect |
| trigger never installed | self_dev post-commit hook (`.git/hooks` = samples only) and its systemd timer; the 04:00 lived-memory reflection timer |
| dead constants | evolution propose arm: `V1_ALLOWED_TARGET=""` + `evidence_count` hardcoded 0 vs MIN 10; worker polls an unfillable queue |
| wired to the wrong ear | capability-gap detector fires on **owner text lexical match** only — no failure/refusal telemetry feeds it (D1's missing runtime sense proved this: the organ never fired); and plan→code was never built |
| read-broken | dream training eval reads `cycle_scores` — **no writer exists in the repo**; daily digest queries `wonderings` in the wrong DB |
| frozen input | `lived_graph` read into prompts, unwritten since **May 11** — three-month-old graph beliefs enter cognition; `entity_index` has no production writer |
| exposure ≠ outcome | `mark_heeded` fires on *surfacing*, never on behaviour change, and is never read back; retrieval stats are exposure-only by prior ruling |
| double-excluded | `card_rejected` events are in `SCAR_CLASSES`, filtered by the reader AND by `format_for_prompt`; the neutral renderer exists with zero callers ("intentionally not wired") |
| callerless / orphaned | temperament, autonomy_preferences, maintenance_proposals, novelty_harbor, gestation_claims, evolution.db, workshop (operator-only), reflection chapter layer |

### Corrections to the preliminary snapshot

"Exhaust hot, derivation idle" was too strong. Arbitrated:

> **The exhaust layer is hot. The derivation layer is largely ARMED but
> STARVED — and self-inscription is blocked, once by authority and once
> by ruling.**

Reflection runs nightly but is capped at one lesson per night drawn from
a window that excludes conversation. Scar tissue is on but has fired
five times ever (dedup merges repeats). Self-card is on but its
substance layer (`soul.local.md`) is empty — partly BECAUSE the nightly
writer is authority-refused. M1 is armed but has promoted nothing in 2.5
months. The one high-throughput loop (tool failures) reaches only the
chat planner, only for a week, only when the owner's words happen to
match.

## Interaction with the known contamination

The 109 synthetic `/srv/calib` `tool_failure` rows sit inside the ONE
live consequence loop. Exposure is bounded by its read shape: the
planner block matches user text and looks back 168 hours, so their
live-cognition exposure **expires 2026-09-07**; after that they are
display-only debris. (Still not to be deleted before characterization.)

Also present in-window: **164 `capability_degraded` rows for the
grounding judge** (`error_class=timeout`) — retrievable by the same live
loop whenever owner text matches. This is the discovery path for the
next episode's question. **Do not tell Maez.**

## Discarded agent claim

The "examined-life token stripped from docs" report is refuted — the
token appears in the cited files. The organ is docs-only; the grep
anomaly was the agent's own.

## Implication for phase 2 (no designs yet)

The census says the smallest honest interventions are **joins and
authority seams, not new organs** — e.g. the missing ancestry column
between turn-outcome verdicts and memory identity is exactly "how
evidence ancestry is carried", which the machinery/content rule permits;
the consequence loop's absence from synthesis and autonomous cycles is a
scope seam; the nightly self-note's authority collision needs an owner
ruling (it sits at the intersection of the born-dead family and the
2026-06-29 severance ruling — the RIGHT fix must honor both). Owner
rules on which seam, if any, before anything is built.

**CORRECTION (2026-08-31, post-archaeology).** Two entries above were
filed as severed joints and are not. M1's silence is its eligibility
gates working correctly against a changed conversational register, and
the conversation exclusion is a ratified, change-controlled protection
with a red test. Both were misread the same way: an absence of output
taken as a broken mechanism, when the mechanism was declining to fire.
That is this project's own recurring error — **absence is evidence of
absence only when coverage is known** — committed by the census against
the machinery it was censusing.

Also corrected: `lived_episodes.db` holds **119 episodes** (90
reflection, 15 core_memory, 5 followup_doc, 5 scar, 4 telegram_exchange),
not the 532 in the liveness snapshot — that figure summed rows across
every table in the file.

Open verification carried forward: whether the runtime env layer reaches
every consumer that matters.
