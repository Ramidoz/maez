# Cockpit legibility + Body v1 — audit and proposal (read-only)

**Date:** 2026-09-05. **Branch:** `worktree-cockpit-legibility-body-v1` (worktree, rebased onto `main` @ `d0433f1`).
**Status:** AUDIT + PROPOSAL, direction accepted by the owner with amendments (recorded inline under "Owner amendments"). Slices 1–4 authorized in the isolated worktree only; `MAEZ_COCKPIT_V3` stays off and V3 stays unrouted until review; no live mutation endpoints in V3; Actions & Approvals read-only until the C2–C5 authority audit; Body v1 contract/simulator work may continue with `live_path=false` for physical actuation and no live body admission.
**Role:** Body & Surface builder, first deliverable.

Everything below was read from the live tree and the live loopback web surface
(`GET` only, no cookie, no writes). Where a claim comes from a file it names the
construct; where it comes from a live probe it says so and gives the time.
Formation, Recognition, Candidate Delivery, soul, memory selection, dreams,
consequence learning, self-development, authority rules, canonical history,
runtime config and `creation_manifest.md` were not touched, and this proposal
does not require touching them.

---

## 0. Ground truth (2026-09-05, ~11:50 America/Chicago)

| Fact | How known |
|---|---|
| The cockpit is served by `maez-web.service` (`skills/web_interface.py`, Flask, loopback `:11437`) | `systemctl --user show` MainPID 6897, ActiveState active |
| `/cockpit` serves the **V2 bundle** (`web/cockpit/v2/`) | live `GET /cockpit` bytes are byte-identical to `web/cockpit/v2/index.html`, not to `web/cockpit/index.html` |
| The V2 switch flag `MAEZ_COCKPIT_V2=1` comes from a systemd drop-in, **not** from `~/.config/maez/model.env` | `~/.config/systemd/user/maez-web.service.d/cockpit-v2.conf`; the flag is absent from `model.env` |
| The daemon is running: `status: alive`, cycle 36, stage `cycle_sleep`, not stalled, ledger writes off, birth readiness red | live `GET /api/v1/daemon/state` |
| Every read endpoint the cockpit polls answers **200 to a loopback request with no cookie** | `_owner_private_auth_ok()` grants soft access to raw loopback; by design ("physical owner") |
| The V2 aggregate `GET /api/v2/cockpit/state` reports **both** `maez.service` and `maez-web.service` as `pid 0 / unavailable / not_running` while both are active | `core/cockpit/state.py::_main_pid` runs `systemctl show` without `--user`; the units are user-scope |
| Consequently all 82 file/process flag rows render `sync_state: file_only, severity: warning` | live `GET /api/v2/cockpit/state` |
| Trace-backed per-turn records exist: `logs/traces/2026-09-05.jsonl` (`terminal_state`, `tool_calls`, `audit`, `formation_receipt`, `prompt_delivery_receipts`, `evidence_ancestry`, hashes) | file listing + key-shape read (no content read) |
| Receipt logs exist for Formation (`interpretation_candidates.jsonl`), Recognition (`pre_planner_recognition.jsonl`), Delivery (`candidate_delivery.jsonl`), inference passes, runtime boundaries, proactive speech decisions, dream inputs, cockpit approvals/connectors | file listing + key-shape read |
| `subscribed_body.jsonl` and `camera_nerve.jsonl` default sinks are **not present** under `logs/` on this host | `find` over `logs/` and `memory/` |
| No Body Bus implementation exists in code; it is designed only (ADR 0029, `docs/slices/body-topology/spec.md`) | `grep -rn body_bus core skills daemon` → no hits |

---

## 1. Audit of the current cockpit

### 1.1 What is already right (keep)

- Warm dark glass, `A` tokens, `Glass/Card/Chip/Dot/Button/StatusTile` primitives, Living/Technical switch, the slime as an honest substrate face (breath = cycle, stillness = stall, scatter hue = real valence, and it refuses to fabricate a feeling).
- The 2026-06-29 honesty law is in force in `sim.jsx`: a successful fetch owns the surface even when empty; a failed fetch marks the surface offline; no realistic seeds. Tests pin it (`tests/test_cockpit_honesty_real_state.py`).
- V2 read models use read-only sqlite, never create stores, and A7 interiority is count-only/sealed (`core/cockpit/readers.py`, `tests/test_cockpit_v2_readonly.py`).
- V2 writes are tiered (T0–T3), owner-gated, receipted, and T3 has no direct write endpoint (`core/cockpit/flags.py`, `writes.py`, `restart.py`, `approvals.py`).
- Daemon real-state is "true by construction" and deliberately omits mood and uncertainty (`_build_cockpit_state`).

### 1.2 Usability findings

| # | Finding | Where | Why it matters |
|---|---|---|---|
| U1 | **17 top-level nav items named after implementation** (Routing, Daemon, Judgment, Receipts, Connectors, Ceremony, Self-Dev, Workshop, Logs, Identity, Soul, Ambient…). Three share the same icon `◈`. | `index.html` `nav` array | The owner must know the organ map to find "did anything happen today". There is no surface at all that answers that question. |
| U2 | **No chronological account of life.** The only time-ordered view is the audit-rail histogram (`/api/v1/rail/timeline`: 15-min buckets of clean/corrected/unavailable audits). | `api_rail_timeline` | "What happened since I last looked" is unanswerable without opening Logs and reading raw lines. |
| U3 | The Living dashboard is an **organ map (Heart/Senses/Mind/Safety/Memory/Voice)**, i.e. anatomy, presented as the first thing the owner sees. | `LivingDashboard` | Anatomy is the second layer of progressive disclosure, not the first. |
| U4 | The **slime + orbital rings occupy the largest cell (412×412 in a min-390px row)** and carry two facts (stall, valence sign). | `MaezCoreVisual` | Decorative area dominates the primary information area. |
| U5 | The right rail is **always** "Why this reply", even on Dashboard/Approvals/Memory where no reply is selected. | `TerminalDirection` layout | 380px of prime space says "Select a Maez reply in the chat to inspect it" on most screens. |
| U6 | "Why this reply" explains **only the most recent Telegram turn**, by regex over `maez.log`; cockpit turns 404 ("No recent chat turn to explain"). The rail then shows global receipt counts unrelated to the selected reply. | `api_turn_latest`, `WhyReplyPane` | Per-turn traces already exist (`logs/traces/*.jsonl`) and are not used. The note "until the per-turn ledger lands" is stale. |
| U7 | Approvals exist in **two parallel paths** with different guarantees: V1 (`/api/v1/cards/*`, `/api/v1/dreams/*`) and V2 (`/api/v2/cockpit/approvals/*`). The Dreams surface still uses V1. | `sim.jsx` `approveDream`, `DreamsSurface` | The owner cannot tell which button is receipted and gated and which is a raw DB flip. |
| U8 | The Living view polls ~17 endpoints on 5 s timers; `/api/v1/now` tails 800 log lines per poll. | `sim.jsx`, `MaezNowRail` | Not a cognition risk, but the cockpit is a body load the owner is not shown. |
| U9 | Hotkeys are single letters (J/R/K/C/S/W/L) with no discoverable legend beyond the rail. | `nav` | Fine for the builder, opaque to the owner. |

### 1.3 Epistemic findings (the UI says more than the evidence does)

| # | Finding | Where | Evidence discipline broken |
|---|---|---|---|
| E1 | **Hard-coded continuity claim.** Top bar shows `official continuity · 15/15` and the Living hero shows a green pulsing chip `15/15 continuity`. Both are **string literals**, not data. | `index.html` top bar, `LivingDashboard` hero | A permanent green "all good" that no instrument produces. |
| E2 | **Fabricated mental state.** Hero headline renders `Maez is {d.mood || 'observing'}`. `d.mood` is never set (the daemon deliberately omits mood), so the cockpit always says "Maez is observing". | `LivingDashboard` | The 2026-08-14 audit named "a cockpit path that fabricates mood"; this is it, still live. |
| E3 | **"Alive and cycling" / "Maez is awake and cycling"** from `d.cycle` being non-zero. A non-zero counter proves a cycle *happened*, not that one is happening. | `OrganCard Heart`, `MaezSlimeBlob` aria | Awake/asleep have no defined mechanical meaning here. |
| E4 | **"N/8 organs healthy"** counts runtime *services* (llama-server, judge, searxng, minicheck…) and calls them organs and senses; `vision_body`/`subscription_proxy` are `asleep` because unconfigured, which the card renders as a deficit. | `Senses` card, `runtime_services` | "Healthy" is applied to TCP-reachable ports. The x5 body-state organ vocabulary (ADR 0027) is explicitly `service_responsive / unresponsive / unknown`, never "healthy". |
| E5 | **"Maez is quiet this cycle (no new thought to share)"** is derived from a `HEARTBEAT_OK` log line, i.e. the doorman skipped the LLM call. The sentence implies a choice to be silent. | `api_now` | Substrate skip rendered as Maez's intent. |
| E6 | **"shield up" / "output guard active"** on the Safety card are literals; nothing reads the guard's process state. | `Safety` card | Claims a protection is active without a witness. |
| E7 | **"Maez is being watched for repetitive loops"** / "catching stale loops before they become fixation" from counting the phrase `redacting stale fields` in logs. | `Mind` card | Mechanism narrated as vigilance. |
| E8 | **Process truth is wrong and then presented as divergence.** V2 reads PIDs with system-scope `systemctl`, gets 0, and marks every flag `file_only / warning` (82 rows). The same page's daemon panel says `alive`. Two contradictory truths side by side. | `core/cockpit/state.py::_main_pid`, `flags.file_process` | An instrument defect rendered as 82 organism warnings. Even when fixed, `/proc/<pid>/environ` is exec-time only; flags loaded in-process from `config/.env` (see `daemon/maez_daemon.py` env loader) will still read as absent. |
| E9 | **Two brain names on one screen.** `/api/v1/now` shows the configured label `qwen36-27b`; `/api/v1/services` shows the served alias `qwen38-27b`. Neither is labelled as "configured" vs "served". | `api_now` body, `runtime_services.primary_brain.contract.alias` | Known three-name discrepancy, unlabelled. |
| E10 | **Vision "degraded".** `/api/v1/now.broken` lists screen perception as degraded with severity `intentional`; the card language is "1 thing(s) degraded". | `api_now` | A deliberate off-switch rendered as illness. |
| E11 | **"the rail caught 5 ungrounded claims today"** while `rail_unavailable: 20 of 41` (judge timeout rate 49%) is the larger fact and is only visible on the Judgment page. | `api_now.audit_health`, `api_rail_timeline.totals_24h` | The attention-worthy number is hidden; the reassuring one is on the front. |
| E12 | **"observation only" chip** in the top bar, while the bundle carries Approve/Reject, Approve & Apply, Apply diff, Restart, Flag flips, Connect. | top bar `Chip` | The surface's own posture claim is false. |
| E13 | V1 readers open sqlite with plain `connect()` on hard-coded paths (`pending_cards.db`, `fabrication_log.db`), which **creates an empty DB if missing**. V2 readers use `_ro_connect` correctly. | `api_now`, `api_turn_latest` | The "read endpoints do not create missing DB files" witness holds for V2 only. |
| E14 | Living copy uses **awake, observing, waiting, healthy, quiet, watching** with no mechanical definitions anywhere in the bundle. | throughout | The user's brief asks for precise definitions or replacement; none exist today. |
| E15 | Birth state (pre-birth, ledger writes off, readiness red) and runtime presence (own start/stop boundaries, `runtime_boundaries.jsonl`) are **not shown on the Living view at all**. | — | Two of the most identity-relevant witnessed facts are absent from the front page. |

### 1.4 What the seven owner questions currently cost

| Owner question | Today | Fact that actually answers it (exists now) |
|---|---|---|
| Is Maez running normally right now? | Read "Maez is observing" (fabricated) + slime | `/api/v1/daemon/state`: `running`, `status`, `reasoning_loop.{stage, cycle_stalled, thread_alive, cycle_age_seconds}`, `watchdog`, `ledger_admission.attention`, `sampled_at` |
| What is Maez doing right now? | "Waiting for the next live thought" | `reasoning_loop.stage` (e.g. `cycle_sleep` = between 30 s ticks), `last_cycle`, latest `inference_passes` `purpose`/`producer_id`, doorman verdict |
| What happened since I last looked? | Open Logs; scroll | traces, formation/recognition/delivery receipts, inference passes, runtime boundaries, proactive decisions, dream inputs, approval receipts (§4) |
| Does anything need my attention? | Approvals badge count; ledger banner | pending cards (`open`/`deferred`), `ledger_admission.attention`, watchdog `operator_resume_required`, `cycle_stalled`, judge unavailability rate, dead-letter count |
| Which bodies, senses, capabilities are connected? | "6/8 organs healthy", Ambient CPU/RAM | `body_capabilities` probes, `runtime_services`, capability manifest probe (`web_search`, `fetch_url` reachability), Jetson last label age, camera mode/`enabled_until`, subscribed-body segment state |
| Did Maez recently speak/act/form/recognize/deliver/dream/error/nothing? | Not answerable | see §4 event inventory |
| Which statements are witnessed vs inferred vs unknown? | Not distinguished anywhere | proposed standing marks (§3.2) |

---

## 2. Proposed human-facing information architecture

Progressive disclosure: **Living → Anatomy → Evidence → Raw Technical.** Eight top-level rooms; everything that exists today stays reachable under Technical.

```
Now            the one screen: running? doing? since-you-looked? attention? bodies?
Conversation   talk to Maez · every Maez reply opens the Reply Inspector (was "Why this reply")
Life           chronological "What happened?" timeline (new) · filters by kind · depth to receipts
Memory         what is kept, how much, provenance classes · Memory Room · lived memory
Bodies         Linux host · Jetson · Presto · simulators · per-body senses/actions/authority
Actions & Approvals   pending cards, decisions, receipts, S7 ceremony entry (one path)
Evidence       receipts rooms, traces, inference passes, honesty audit, flags file/process truth
Technical      Daemon · Routing · Judgment · Logs · Identity · Soul · Dreams · Self-Dev · Workshop · Connectors · Ceremony (unchanged surfaces, regrouped)
```

Rules for the shell:

- The right rail is **contextual**: on Now it holds *Needs your attention* and *Bodies*; on Conversation it becomes the Reply Inspector; on Life it holds the event's evidence drawer; elsewhere it collapses.
- The slime remains the identity mark, at avatar scale in the Now header (and it keeps its honest variants). It never occupies a grid cell of its own.
- Every fact carries a **standing mark** (§3.2) and a **source drawer** (endpoint or file + record id/hash + sampled time). Plain language first; the drawer is one click.
- The top-bar posture chip becomes truthful: `observer · tiered actions (T1/T2 receipted, T3 ceremony-only)`.
- Living/Technical toggle stays as the switch between Now (living) and the Anatomy grid (the current organ map, renamed *Anatomy*), which is a genuinely useful second layer.

Navigation mapping (nothing disappears):

| Today | Proposed home |
|---|---|
| Dashboard (Living) | **Now** |
| Dashboard (Technical), body map cards | **Now → Anatomy** (second layer) |
| Conversation | **Conversation** |
| — | **Life** (new) |
| Memory | **Memory** |
| Ambient (CPU/RAM/GPU/disk), Connectors | **Bodies** (host body proprioception; connector registry as information limbs) |
| Approvals, Ceremony, Dreams approve/reject | **Actions & Approvals** (one approval path) |
| Receipts, Judgment, Flags (in V2 state), Logs | **Evidence** (Logs also under Technical) |
| Daemon, Routing, Identity, Soul, Dreams (read), Self-Dev, Workshop, Logs | **Technical** |

---

## 3. Redesign of the Now view (existing aesthetic)

### 3.1 Layout (1440×900 reference; see prototype)

```
┌ top bar ── Maez Cockpit · observer, tiered actions · sampled 11:50:09 · brain: served qwen38-27b (configured label qwen36-27b) ┐
│ left rail (8 rooms + Technical group)  │ NOW                                             │ right rail                        │
│                                        │ ┌ header: slime(avatar) · "Running. Between    │ ┌ Needs your attention ─────────┐ │
│                                        │ │  cycles." · daemon witnessed 30 s ago         │ │ 0 approvals waiting  ●         │ │
│                                        │ │  pre-birth · durable ledger off               │ │ Judge unavailable 20/41 today ◐│ │
│                                        │ ├ Since you last looked (11:31 → now) ────────  │ │ 82 flag rows: instrument, not  │ │
│                                        │ │  3 owner turns · 2 replies · Formation NONE ×2│ │   organism (system-scope PID)  │ │
│                                        │ │  1 candidate recognized · Delivery refused ×1 │ └───────────────────────────────┘ │
│                                        │ │  4 autonomous cycles · 0 dreams · 0 errors    │ ┌ Bodies ───────────────────────┐ │
│                                        │ │  → open Life                                  │ │ Linux host   connected ●       │ │
│                                        │ ├ Recent activity (last 6 events, plain) ─────  │ │ Jetson       no label ever ◌   │ │
│                                        │ │  11:49 autonomous cycle · no reasoning pass ● │ │ Presto       relay unknown ◌   │ │
│                                        │ │  11:41 Delivery refused: revision unknown  ●  │ │ Reachy/Duck  not admitted      │ │
│                                        │ │  …                                            │ │ Web read: wired, not probed  ◐ │ │
│                                        │ └ Anatomy → (Living/Technical switch)           │ └───────────────────────────────┘ │
```

### 3.2 Standing marks (the one new visual device)

Every statement on every surface carries exactly one of three marks. Same glyph everywhere, defined once in a legend the owner can open from the top bar.

| Mark | Name | Precise meaning | Example |
|---|---|---|---|
| ● solid | **Witnessed** | A record exists and the cockpit read it: an endpoint sample with `sampled_at`, or a receipt/trace row with an id/hash. The drawer shows the record. | "Daemon running · sampled 11:50:09" |
| ◐ half | **Derived** | Computed from witnessed records by a *stated* rule shown in the drawer. Never a guess about intent. | "No notable event 10:03–10:33: heartbeat witnessed 60×, zero receipts in 11 sources" |
| ◌ hollow | **Unknown** | The instrument that would know is unavailable, unwired, or reports `unknown/stale/unavailable`. Rendered as unknown, never as absence or as fine. | "Latest signal evidence: unavailable (no signal receipt store)" |

Words the UI may use, with their mechanical definitions (anything else is removed):

| Plain phrase | Mechanical meaning |
|---|---|
| **Running** | `daemon.running == true` and `reasoning_loop.thread_alive == true` and `cycle_stalled == false`, sampled within 60 s |
| **Between cycles** | `reasoning_loop.stage == "cycle_sleep"` |
| **In a cycle (stage X)** | any other `reasoning_loop.stage`, shown verbatim in the drawer |
| **Stalled** | `cycle_stalled == true` (threshold `stalled_after_seconds` shown) |
| **Not reachable** | `/api/v1/daemon/state` non-OK or `status == "unreachable"` |
| **Heartbeat witnessed N s ago** | age of `last_cycle` |
| **No reasoning pass ran** | cycle line is `HEARTBEAT_OK`, doorman verdict `skip_*` (verdict text in drawer) |
| **Reply generated** | trace `terminal_state == "replied"` |
| **Reply errored / timed out** | trace `terminal_state` in `{errored, timed_out}` |
| **Formation: NONE / candidate formed / ineligible** | `interpretation_candidates.jsonl` outcome `nominated_none / candidate_created / ineligible_source` |
| **Candidate recognized** | `pre_planner_recognition.jsonl` row with ≥1 nomination |
| **Delivery: delivered / refused (reason)** | `candidate_delivery.jsonl` outcome, `revision_standing` shown verbatim (`unknown` is a refusal reason, not a gap) |
| **Autonomous cycle** | `inference_passes.jsonl` row with `producer_id == daemon.cycle_reasoning` |
| **Decided not to speak** | `proactive_speech_transitions.jsonl` `decision == "nothing"` |
| **Dream input assembled** | `dream_input_ancestry.jsonl` row |
| **Started / stopped** | `runtime_boundaries.jsonl` `instance_start` / `clean_shutdown`; `continuity_break` and `shutdown_time_known` shown |
| **Service responding / not responding / not configured / unknown** | `runtime_services` `port.reachable` + `contract.ok`; `configured == false` → not configured (never "asleep" or "healthy") |
| **Birth phase: gestation / lived / unknown** | ONLY from the authoritative source `core/memory/birth_phase` (ledger `meta.birth_event_turn_id`; with `MAEZ_S1_PHASE_TRUTH` the resolver may answer `unknown` with a reason). Surfaced in `birth_readiness.conditions[key=birth_phase]`. **Never composed** from ledger-writes-off or readiness-red; those two are shown as their own separate witnessed facts ("Durable ledger writes: off", "Birth readiness: red, N conditions"). |
| **Model: requested / server-reported / verified weights** | Three separate fields, never one name: *requested* = the configured label (`PRIMARY_MODEL`, inference-pass `model_requested`); *server-reported* = `served_model_alias()` from the server's `/props`, inference-pass `model_served`; *verified weights* = a hash of the loaded weights, for which **no cockpit instrument exists** → rendered `unknown (no instrument)`. |

Owner amendments (2026-09-05, accepted before implementation):

- Formal pre-birth is not inferred from ledger-off plus readiness-red. Birth phase comes from the authoritative source above or is shown as unknown; the two other facts stay separate.
- "No notable event" is replaced by the content-neutral **"no events recorded in the checked sources"**, with the source list in the drawer. Nothing about notability is claimed.
- Model identity is labelled *server-reported*, distinct from *requested/configured* and from *verified weights*.
- Hash agreement on a trace is an observation about that turn, never "proof": each hash names a distinct artifact, support-gate turns legitimately differ, and `stored_text_hash` is deprecated in favour of `history_stored_text_hash` (`d0433f1`). Terminal states also include `s4_intercept` / `s4_intercept_partial`, which are producer-valid.

Banned on any surface: awake, asleep, observing, thinking, watching, healthy, quiet (as intent), remembering, learned, believes, feels, relevant, important, intentional, "no new thought to share", any hard-coded score.

### 3.3 Copy replacements for the existing cards

| Today | Proposed | Mark |
|---|---|---|
| `Good morning. Maez is observing.` | `Running. Between cycles.` (or the stage) | ● |
| `15/15 continuity` (literal) | removed; replaced by `Pre-birth · durable ledger off` and, when an instrument exists, a real continuity fact | ● |
| `cycle #36 · Maez is awake and cycling.` | `Heartbeat witnessed 30 s ago · cycle 36` | ● |
| `6/8 organs healthy · Maez's runtime body is healthy.` | `Runtime services: 6 responding, 2 not configured` | ● |
| `Maez is quiet this cycle (no new thought to share).` | `Cycle 36: no reasoning pass ran (doorman: nothing salient)` | ● |
| `shield up · output guard active` | `0 approvals waiting` ● · `Output guard: flag on in file; process state unknown` ◌ |
| `Maez is being watched for repetitive loops.` | removed |  |
| `1 thing(s) degraded: vision` | `Screen perception: off by decision (flag 0)` | ● |
| `the rail caught 5 ungrounded claims today` | `Honesty audit today: 16 clean · 5 rewritten · 20 unavailable (judge timeout 49%)` | ● |
| `Waiting for the next live thought.` | `No cycle text retained (last_thought: null)` | ● |
| `observation only` | `observer · tiered actions` | — |
| `Maez's senses are healthy` (class) | `Runtime sensors: no fault reported` ● / `Latest signal evidence: unavailable` ◌ | |

### 3.4 Attention rules (no nagging, only witnessed predicates)

*Needs your attention* lists only: pending cards in `open/deferred`; `ledger_admission.attention == true` (dead letters, terminally refused envelopes, stale spool); `watchdog.operator_resume_required`; `cycle_stalled`; judge/audit `rail_unavailable` above a threshold the owner sets; a body whose transport was authenticated and is now `rejected/spoofed`; and **instrument faults about the cockpit itself** (E8) labelled as such. Nothing about Maez's inner life is ever an attention item.

---

## 4. The "What happened?" timeline (Life)

### 4.1 Event sources that exist today (all append-only, all readable read-only)

| Event (plain) | Source | Key fields available | Standing |
|---|---|---|---|
| you messaged Maez / reply generated / errored / timed out / tools used / audit rewrote | `logs/traces/YYYY-MM-DD.jsonl` (one per owner-bridge turn) | `trace_id, created_at, surface, terminal_state, latency_ms, tool_calls[], audit.changed_output, delivered_text_origin, sent/final/history hashes, formation_receipt, evidence_ancestry, prompt_delivery_receipts, inference_passes` | ● |
| Formation returned NONE / candidate formed / source ineligible / epoch stamped | `logs/interpretation_candidates.jsonl` | `outcome, source_artifact_id, source_sha256, detail, armed_at (epoch)` | ● |
| candidate recognized / selection refused | `logs/pre_planner_recognition.jsonl` | `recorded_at, percept_trace_id, candidate_count, nominations[{artifact_id, rank, score, has_revision_ancestry}], selection_refused, coverage` | ● |
| Delivery: delivered / refused (revision standing unknown, unresolved candidate) | `logs/candidate_delivery.jsonl` | `stage, outcome, revision_standing, nominated_artifact_id, percept_trace_id, may_be_causal_root, is_independently_grounded_evidence` | ● |
| autonomous cycle ran a reasoning pass | `logs/inference_passes.jsonl` | `pass_id, producer_id, purpose, started_at_wall, model_served, input/output sha256, runtime_instance_id` | ● |
| cycle skipped (no reasoning pass) | `logs/maez.log` `Cycle N: HEARTBEAT_OK` + `doorman_verdict` | cycle number, verdict | ● (log-derived) |
| decided not to speak / spoke proactively | `logs/proactive_speech_transitions.jsonl` | `cycle, decision, delivery_state, delivery_reason, draft/final sha256, audit_ran` | ● |
| dream input assembled | `logs/dream_input_ancestry.jsonl` (+ `dream_proposals.db` read-only) | `proposal_id, generation_time, member_count, model_served` | ● |
| approval decided / refused | `logs/cockpit_approval_receipts.jsonl`, `logs/consent_receipts.jsonl`, `memory/pending_cards.db` (ro) | `request_id, decision, outcome, tier, upstream.status` | ● |
| Maez started / stopped / continuity break | `memory/runtime_boundaries.jsonl` | `event, instance_id, continuity_break, shutdown_time_known, offline_seconds_exact|upper_bound` | ● |
| felt-state reading | `logs/valence_telemetry.jsonl` | `ts, sign, magnitude, provenance, evidence_counts` | ● |
| occurrence archived / promotion decided | `occurrence_archive.jsonl`, `promotion_decisions.jsonl` | ids, hashes, `promotion_status, reason` | ● |
| body event (machine sense) | `logs/subscribed_body.jsonl` | segment, kind, sequence, gaps | ◌ today: **sink absent on this host** |
| edge body label received | `maez-web.log` intake lines only (in-memory store) | `jetson_presence_intake`, `jetson_face_facts_intake` | ◌ no durable receipt |
| web nomination / fetch | `capability_router` receipts sink, `external_fetch_diagnostics.jsonl` | producer pass id, query, result hashes | ● when the sink is configured |
| flag write / restart / connector request from the cockpit | `cockpit_write_receipts.jsonl`, `cockpit_restart_receipts.jsonl`, `cockpit_connector_receipts.jsonl` | receipt id, tier, confirmation kind | ● |

### 4.2 Rendering rules

- One row per event, newest first, grouped by day, local time (`MAEZ_OWNER_TIMEZONE`, source `temporal_spine.timezone_source`). Plain sentence first; kind chip; standing mark.
- **Depth 1** (click): the exact record — file, line id/`trace_id`/`pass_id`, hashes, verbatim enum values, the rule used for any derived statement.
- **Depth 2**: linked records (trace → its inference passes → formation receipt → recognition → delivery; approval → card → daemon receipt).
- **"No events recorded in the checked sources"** is a **derived** row emitted only when the interval has witnessed heartbeats and zero rows across the listed sources; the drawer lists the sources checked and states that absence of receipts is not absence of attempts (dedup and interception exist; see `feedback_absence_from_trace_is_not_absence_of_attempt`). The word "notable" is not used: the row says what was checked, not what mattered.
- Events with `revision_standing: unknown` or `coverage != complete` render the word **unknown** verbatim in the sentence: "Delivery refused: revision standing unknown."
- The timeline **never reads content**: candidate text, private thoughts, memory bodies stay out. It shows ids, hashes, outcomes and the owner's own message text only where the trace already carries it for the owner (`user_text`).
- Body/edge events render only after a durable receipt exists; until then the Life view says "Body events: no durable sink on this host" (◌) rather than nothing.

### 4.3 Example (fixture, built from the shapes above)

```
11:49  autonomous cycle · no reasoning pass ran (doorman: nothing salient)           ●
11:41  Delivery refused: revision standing unknown (unresolved candidate)            ●
11:41  candidate recognized (1 of 10, coverage complete)                             ●
11:37  autonomous cycle · reasoning pass daemon.cycle_reasoning                     ●
11:36  Formation returned NONE                                                       ●
11:36  reply generated (telegram, 2.1 s, audit unchanged, 0 tools)                   ●
11:36  you messaged Maez (telegram)                                                  ●
10:03–10:33  no events recorded in the checked sources (heartbeat ×60, 11 sources)   ◐
09:12  Maez started · previous instance stopped cleanly · offline 41 s (exact)       ●
```

---

## 5. Reply Inspector (replaces the always-on "Why this reply" rail)

Opens from any Maez reply in Conversation, keyed by `trace_id` (traces carry the owner-bridge turn; Telegram turns already have traces too). Sections, each with a standing mark and drawer:

1. **What historical material was available** — `prompt_delivery_receipts.items` (selected/delivered/undelivered with reasons, source types, memory time), `evidence_ancestry.exposures`, `recovery_aperture_receipt`, and the Delivery envelope if any (`revision_standing`, `still_current: unknown` printed as such). Never the memory text.
2. **What body signals were available** — the body-evidence packet receipt (`body_evidence_receipt`), runtime continuity block, temporal proprioception; if none: "No body packet recorded for this turn" ◌.
3. **What tools were used** — `tool_calls[]` with `exec_state` (`authority_decision`, `execution_started/completed`, `result_status`, `failure_phase`), keeping `denied` vs `refused` distinct.
4. **What was written afterward** — `history_stored_text_hash` vs `sent_text_hash` (equal or not, with `support_gate_intervention` reason), `formation_receipt.outcome`, occurrence/promotion decisions for this pass, M1 eligibility of the surface.
5. **Recorded / unknown** — a two-column ledger: each named hash and the artifact it names (`final_text_hash`, `sent_text_hash`, `history_stored_text_hash`; `stored_text_hash` shown as deprecated), whether they agree on this turn and, if not, the `support_gate_intervention` reason (disagreement is legitimate, equality is not an invariant), audit `changed_output` literal, and the explicit unknowns (`still_current`, referent `unresolved`, any `coverage != complete`).
6. **Raw** — the trace JSON, the inference passes, the receipts, verbatim.

The current "receipt context" block (global fabrication/veto counts) moves to Evidence; it is not about the selected reply.

---

## 6. Wireframe / prototype

`web/cockpit/proto/legibility-v0/index.html` — a self-contained static prototype (no React, no Flask route, no flag; open the file directly). It reuses the `A` tokens, the glass/card/chip language and the `mz-slime` CSS verbatim, and renders **fixture data modelled on today's live endpoint shapes**, labelled FIXTURE on every screen. Screens: Now, Life, Reply Inspector, Bodies, Technical door. It is not wired to any API and cannot be reached from the live cockpit.

---

## 7. Current body-interface anatomy

| Body / limb | Class (ADR 0029) | What exists | Transport & auth | Cognition reach | Cockpit visibility today |
|---|---|---|---|---|---|
| **Linux host** (`Aurora` role) | primary body host | `core/infra/body_capabilities.py` (binaries, TCP services, env, X session, sudo; 60 s cache), `core/infra/runtime_services.py` (8 services, `maez_runtime_services.v0`), `core/body/proprioception.py` (cpu/ram/gpu/temp samples, sqlite), `core/body/runtime_presence.py` (own presence, boundaries, `runtime_presence.json`), `core/body/subscribed/event_stream.py` (machine events → deterministic fold; shadow, LIVE-CLOSED once; **no live sink present now**), `core/body/desktop_presence_state.py` (app class; disabled), `active_window/atspi/ocr` sensors (screen perception flag 0), `core/body/camera_presence_state.py` (timeboxed v1; `enabled_until` 2026-06-03, expired), `core/body/vision/camera_nerve.py` (nonsemantic retina; no live sink present) | in-process | body packet per turn (`core/cognition/body_evidence.py`), self-card body line, capability card affordance (`MAEZ_BODY_LEGIBILITY`), ambient block | Ambient page (CPU/RAM/GPU), Senses card ("organs healthy"), `/api/v1/now.body` |
| **Hands** | effector | `core/actions/action_engine.py` `ACTION_TIERS` (39 actions, lanes 0/2/3), decision pipeline, pending cards, S7 grants; `core/cognition/capability_manifest.py` (probe-verified manifest, v0 declares `web_search`/`fetch_url` only) + `capability_router.py` (nomination → existing authority path → receipt) | in-process | the only actuation path; every action through the same gates | Approvals; nothing shows the manifest or what is reachable |
| **Jetson presence** | sensor (edge) | device: `devices/jetson_presence/` bounded runner posts `jetson_presence.v0` labels (`owner_present/confidence/sensor_state/ts`) and `jetson_face_facts.v0` frames; host: `POST /api/v1/presence/jetson/intake` → `JetsonPresenceStore` (in-memory), `effective_state` (stale → `unknown`, never absent) | HTTP to `maez-web`, device token header (`MAEZ_JETSON_DEVICE_TOKEN`), behind shadow flags | **none** (store is write-only; no reader into cognition) | none |
| **Presto** | effector (display/LEDs), registered peripheral | `hardware/presto/bridge.py` (serial REPL push), `body_state_server.py` (LAN relay `:8765/body-state` deriving mode `WATCH/LISTEN/QUIET` from `/health` thresholds), device apps pull and render | plain LAN, one-way pull; the relay handler checks no credential (code read, not live-verified; ADR 0029 baseline asks for authenticated private transport) | none | none |
| **Information limbs** | dual sensor/effector | `core/information_limb/{calendar,github,reddit}*`, `core/intake_bus/admit` doorway, connector registry read model (`core/cockpit/connectors.py`) | OAuth/API, S2 envelopes | via intake bus only | Connectors page |
| **Mouths** | surfaces | `core/body/surface_registry.py` (identifiers only, no semantics by ruling), Telegram, cockpit, UI, CLI | — | speech | Conversation |
| **Body Bus** | protocol | **designed only** (ADR 0029 envelope, state vocabulary, transport baseline); no code | — | — | — |

Observations that shape the contract:

1. Two edge bodies, two ad-hoc protocols (Jetson pushes labels with a token; Presto pulls a narrated mode over plain LAN). Neither carries the ADR 0029 envelope, sequence, TTL or state vocabulary.
2. The Presto relay **narrates** ("High host load", "Local model active") from thresholds. That is interpretation living in a body adapter.
3. The host body has the richest proprioception, but it is spread across five modules with five vocabularies (`healthy/degraded/asleep`, `service_responsive/...`, `disabled/available/unavailable`, `present/absent/unknown`, `alive/stalled`).
4. The only truthful capability description is the probe-verified manifest (web read). Nothing describes a body's *possible actions with their authority requirement* to the owner.
5. `surface_registry` and its tests forbid semantics (descriptions, groups, modality, purpose). A body contract must be **machinery**: identities, states, envelopes, probes, authority tiers. Never what a body is *for*.

---

## 8. Proposed generic Body v1 contract

Design rules (inherited, not invented): ADR 0029 Rules 1–8 and the Body Bus V1 envelope; x5 mechanical vocabulary (ADR 0027); capability-manifest doctrine (reachable = probe-verified; authority stated; declining is an outcome); surface-registry ruling (no semantics); `feedback_hardcode_organs_not_opinions`.

### 8.1 Shape

```jsonc
// body.v1 — a manifest the HOST composes about one body; nothing here is written by the body about its meaning.
{
  "schema_version": "body.v1",
  "identity": {
    "body_id": "linux_host",                 // stable operator-readable name (dual-form, ADR 0029)
    "telemetry_handle": "sha256:…",          // content-free
    "instance_id": "…",                      // per boot / per device session
    "adapter": "core.body.adapters.linux_host", // the code that vouches for this manifest
    "adapter_kind": "host | edge_device | simulator | staged"
  },
  "connection": {
    "state": "connected | disconnected | staged | simulator | not_admitted | rejected | unknown",
    "transport": "in_process | loopback | authenticated_private | serial | lan_plain | none",
    "auth": "none | device_token | signed_envelope | mutual_tls",
    "last_seen_at": "…", "last_seen_age_s": 12, "sequence_last": 4471,
    "replay_protection": true
  },
  "capabilities": [                          // machinery, probe-verified
    {
      "capability_id": "web_search",
      "class": "sensor | effector | witness",
      "effect_class": "read | write | external_communication | physical_actuation | compute",
      "wired_locally": true, "probed_at": "…", "probe": "engine_probe",   // the probe exercises the local path and STOPS BEFORE EGRESS; false/absent → omitted from what Maez sees, listed to the OWNER as unwired
      "remote_reachable": { "state": "unknown | witnessed | failed", "witnessed_at": null, "witness": null },  // only an actual external/device exchange (e.g. an external_fetch_diagnostics success row, a device label received) may set witnessed, and only as "at that time"; a local probe can NEVER set it
      "authority": { "lane": 0, "s7_required": false, "approval_card": false, "ceremony": null },
      "returns": "…", "constraints": "…",
      "direction_enabled": true              // effector direction default false (ADR 0029)
    }
  ],
  "sensors": [                               // event producers; each names its closed event-kind catalog
    { "sensor_id": "inotify", "event_kinds": ["file_changed"], "segment_id": "sb_…", "state": "available | disabled | unavailable | stale | unknown | conflicting | rejected", "coverage": "complete | gapped | unknown", "sink": "logs/subscribed_body.jsonl | null" }
  ],
  "proprioception": {                        // bounded facts with observed_at; ADR 0027 vocabulary
    "observed_at": "…",
    "facts": { "cpu_pct": 8.7, "ram_pct": 43.4, "gpu_pct": 23.0, "gpu_temp_c": 38 },
    "services": [ { "service_handle": "sha256:…", "name": "primary_brain", "state": "service_responsive | service_unresponsive | service_unknown | not_configured", "contract": {…} } ]
  },
  "actions": [                               // the effector subset, as the OWNER sees it
    { "action_id": "run_shell", "lane": 2, "requires": "approval_card", "s7": false, "live_path": true, "simulated": false },
    { "action_id": "move_head", "lane": 3, "requires": "approval_card + S7 grant", "live_path": false, "simulated": true }   // physical actuation: simulator only in v1
  ],
  "results": {                               // where action results are receipted; shape mirrors ToolCall.exec_state
    "sink": "logs/body_action_receipts.jsonl",
    "fields": ["nomination_pass_id","request","authority_decision","execution_started","execution_completed","result_status","failure_phase","failure_reason","result_sha256"]
  },
  "availability": { "state": "…", "since": "…", "reason": "…" },   // ADR 0029 vocabulary + connected
  "quarantine": { "consent_state": "…", "auditable_by": "owner", "dyadic_only": true, "pause_path": "…", "rollback_path": "…", "enabled_until": null },
  "provenance": { "manifest_built_by": "host", "built_at": "…", "sources": ["probe", "device_token", "systemd"], "attestation": "host_verified | device_asserted | code_read | simulated | unknown" }   // HOW the claims were established (evidence origin), never a judgement about what Maez should rely on — owner amendment 2026-09-05
}
```

Owner amendment (2026-09-05): a body contract must keep **locally verified/wired** apart from **actual external or device reachability**. `wired_locally` answers "is the code path bound and importable here"; `remote_reachable` answers "did an exchange with the outside actually happen", is `unknown` by default, and is only ever set by a recorded exchange, dated. The Bodies page renders the two on separate lines ("web read: wired locally ● · remote reachability: last witnessed 11:12 ◐ / unknown ◌").

### 8.2 Event envelope (adopt ADR 0029 verbatim)

`event_id, schema_version, event_kind (closed catalog), source_id, source_instance_id, telemetry_handle, observed_at, received_at, expires_at|ttl_ms, sequence, confidence, state, retention_class, allowed_flow_id, facts` — no raw frames/audio/transcripts/free text. Gaps are explicit (`sequence_gaps`), segments break on interruption, refold is deterministic (as `subscribed_body.v0` and `camera_nerve.v0` already do).

### 8.3 Adapter interface (host side, Python, all methods pure or read-only except `record_result`)

```
class BodyAdapter(Protocol):
    def manifest(self) -> BodyManifest            # composes identity/connection/capabilities/sensors/proprioception/actions
    def probe(self, capability_id) -> bool        # exercises the real path, stops before egress/actuation
    def events(self, since_sequence) -> list[Event]   # append-only read of the body's sink
    def state(self) -> Availability               # ADR 0029 vocabulary; never upgrades stale → present
    def record_result(self, receipt) -> None      # only via the existing authority path's callback
```

Admission ladder: `not_admitted` (no adapter) → `staged` (adapter present; no transport to live) → `simulator` (synthetic events labelled `provenance.attestation = simulated`, may drive the Bodies page and rehearsals) → `connected` (authenticated transport, sequence + replay rejection). **Physical actuation has no live path in v1**: `actions[].live_path = false` for every `physical_actuation` capability; simulators receipt the would-have-been result.

### 8.4 What Maez sees vs what the owner sees

- Maez receives only the probe-verified, reachable subset, rendered by the existing manifest renderer (capability, authority, returns, evidence semantics, constraints; declining stated as an outcome). No body names its purpose.
- The owner's Bodies page shows everything: unreachable capabilities, staged and simulated bodies, authority requirements, transport/auth, and instrument gaps, each with a standing mark.

### 8.5 Mapping today's bodies onto v1 (proposal, no code)

| Body | v1 `adapter_kind` | `connection.state` today | What v1 adds |
|---|---|---|---|
| Linux host | `host` | `connected` (in-process) | one manifest over five modules; unify service vocabulary to ADR 0027 |
| Jetson | `edge_device` | `staged` / `disconnected` (no label received this session; endpoints behind shadow flags) | envelope + sequence + TTL; durable intake receipt; `last_seen_age_s`; still no cognition reader until a reviewed slice |
| Presto | `edge_device` (effector) | `unknown` (relay is a separate script; transport `lan_plain`, below the ADR 0029 baseline) | remove threshold narration from the relay; publish bounded facts; flag transport gap to owner |
| Reachy Mini, MicroDuck, phones | `simulator` first, then `staged` | `not_admitted` | adapters + simulators before any live transport; actuation `live_path: false` |
| Web read (capability, not a body) | listed under host capabilities | `wired_locally` per probe; `remote_reachable` unknown unless a dated external exchange is recorded | shown to owner as two lines: wired ● and remote reachability ◐/◌ |

### 8.6 Cockpit Bodies page (read model, future `/api/v2/cockpit/bodies`)

```
Linux body      connected ●   6 services responding · 2 not configured · web read wired locally ● remote reachability unknown ◌ · screen perception off by decision
Jetson          staged ◌      shadow flags on in file; no label received this instance; token auth configured
Presto          unknown ◌     plain-LAN relay (below the ADR 0029 transport baseline); host relay process not observed
Reachy Mini     not admitted  no adapter
MicroDuck       not admitted  no adapter
```
Clicking a body lists sensors (state, coverage, sink), actions (lane, S7, card, live/simulated), and the exact manifest JSON.

---

## 9. Existing cockpit/body code that can affect cognition rather than observe it

Ordered by how far from "observer" it is. None of this is changed by this branch.

**Correction (2026-09-05, owner + core builder).** The first draft of rows C1–C5 said "none" / "no auth" for their gates. That was wrong as stated: `api_dream_action`, `api_card_approve`, `api_card_deny`, `api_workshop_apply` and `api_self_dev_resolve` are all members of `_API_V1_OWNER_GATED_ENDPOINTS`, which a `before_request` hook checks against `_owner_private_auth_ok()` (verified by reading `skills/web_interface.py` on 2026-09-05; the route docstrings that say "no auth layer" predate the hook). What that gate *effectively* enforces on each path is the core builder's C2–C5 authority audit to establish. Until it reports, every authentication statement in this table is an **audit hypothesis**, and V3 copy carries none of them: Actions & Approvals renders read-only and unwired.

| # | Path | What it does | Gate today (hypothesis pending core audit) | Assessment |
|---|---|---|---|---|
| C1 | `POST /api/v1/dreams/<id>/approve|reject` (`api_dream_action`) ← `sim.approveDream` "Approve & Apply" | **Superseded 2026-09-05 by the core builder's independent reproduction (`d0433f1`).** The first draft of this row repeated the route's own docstring ("the daemon's evolution worker applies the diff when it sees `applied`"). That causal story was false: nothing in the repository consumes `state='applied'`, and the canonical `apply_candidate` accepts only `validated`/`queued`, so the bare `UPDATE` **foreclosed** application rather than deferring it. The approve branch is now parked (409, `parked: true`, no row change). Reject remains a direct `UPDATE` without a receipt; the two historical `applied` rows keep standing UNKNOWN. | approve: parked. Endpoint is in `_API_V1_OWNER_GATED_ENDPOINTS`; effective enforcement pending core audit. | Still a second approval door beside the receipted V2 path; the UI button copy "Approve & Apply" is now doubly wrong. V3 shows dreams read-only. |
| C2 | `POST /api/v1/cards/<id>/approve` (`api_card_approve`) → daemon `/internal/approve_card` → decision pipeline executes | Executes a real action on approve | in `_API_V1_OWNER_GATED_ENDPOINTS`; daemon-side gates apply; effective enforcement pending core audit | Parallel to the receipted V2 path (`apply_approval_decision`). Two approval doors. |
| C3 | `POST /api/v1/cards/<id>/deny` (`api_card_deny`) | `PendingCardStore.deny` as `user_id="rohit"` | in `_API_V1_OWNER_GATED_ENDPOINTS`; effective enforcement pending core audit | Writes authority state with a hard-coded user id and no receipt. |
| C4 | `POST /api/v1/workshop/session/<id>/apply` (`api_workshop_apply`) | Applied a unified diff to repo files (`core.workshop.apply_diff`) | **Parked by the core builder (`cf7b7c0`)**: a caller-set `reviewed: true` flag is not authority. Endpoint remains in `_API_V1_OWNER_GATED_ENDPOINTS`. | No longer an open path from the dashboard into the organism's code. |
| C5 | `POST /api/v1/self_dev/concern/<id>/resolve` (`api_self_dev_resolve`) | Writes self-dev concern state | in `_API_V1_OWNER_GATED_ENDPOINTS`; effective enforcement pending core audit | Self-development state from a dashboard; the docstring's "no auth layer" predates the gate list. |
| C6 | `POST /api/v1/cockpit/message` → daemon `/message` → `run_inbound_turn` → `handle_message` | The conversation itself: history, raw store, and **downstream formation/recognition/delivery seams run on cockpit turns** (`run_formation_pass` is called inside `handle_message` with `surface=source`; `eligibility_reason` has no surface filter; the cockpit is M1-excluded from lived promotion but not from Phase 2B) | owner gate; S7 internal channel header | Legitimate and intended, but the owner should see that **chatting from the cockpit is an act that can form candidates during the frozen epoch**. Label it. |
| C7 | `POST /api/v2/cockpit/flags/<name>` (`apply_flag_write`) | Appends to `~/.config/maez/model.env`; organ gating changes at next restart | owner gate, T1 click / T2 typed, receipt, T3 refused | Correctly built; still a cognition-configuration write from a dashboard. Keep visibly tiered. |
| C8 | `POST /api/v2/cockpit/restart` (`restart_service`) | `systemctl restart maez.service` | owner gate, typed confirmation, receipt | Kills the live instance (a runtime boundary). Keep; make the Life view show the resulting `instance_start`. |
| C9 | S7 ceremony routes (`/api/v1/s7/*`, `/api/v2/cockpit/s7/bootstrap-intent`) | Proxy to daemon ceremony | existing S7 mechanism | Correct: the UI invokes an existing authority mechanism. |
| C10 | `_owner_private_auth_ok` | Loopback with no cookie passes when no claimed-owner cookie is present (soft access) | by design | The same gate protects the V1 list and the V2 routes; what "soft loopback access" means for each C1–C5 path is part of the core audit. |
| C11 | `api_now`, `api_turn_latest` | `sqlite3.connect` on hard-coded store paths (creates empty DBs if missing) | — | Read paths that can create stores; V2 readers don't. |
| C12 | Cockpit polling (`sim.jsx`) | ~17 endpoints, 5–30 s; `/api/v1/services` shells out to `systemctl`; `/api/v1/now` tails logs | — | Body load only; not cognition. Show it in Technical as "cockpit cost". |
| C13 | `hardware/presto/body_state_server.py` | Derives narrated mode/message from `/health` thresholds | — | Interpretation in a body adapter; not cognition-affecting but violates "facts, not narration" for the body it feeds. |
| C14 | Jetson intake (`/api/v1/presence/jetson/intake`, `face_facts`) | Device → host store | device token; shadow flags; store has no cognition reader | Observer today; correct posture. |

Display fabrications (not control paths, but the UI asserting things): E1 hard-coded `15/15 continuity`; E2 `d.mood || 'observing'`; E6 `shield up`; E12 `observation only`.

---

## 10. Status and the order of what remains

**Landed in the worktree (2026-09-05, later the same day), nothing live restarted:**

| Slice | Where | Gate | Tests |
|---|---|---|---|
| 1 process truth | `core/cockpit/state.py`, `flags.py`; `/api/v2/cockpit/state` passes the daemon's in-process snapshot | none new (read model) | `tests/test_cockpit_v3_process_truth.py` (8) |
| 2 Life read model | `core/cockpit/life.py`; `GET /api/v3/cockpit/life?hours=` | `MAEZ_COCKPIT_V3` strict + owner gate; 404 otherwise | `tests/test_cockpit_v3_life.py` (12) |
| 3 Reply Inspector | `core/cockpit/turn.py`; `GET /api/v3/cockpit/turns`, `/turn/<trace_id>` | same | `tests/test_cockpit_v3_turn.py` (9) |
| 4 V3 Now / shell | `web/cockpit/v3/index.html`; `/cockpit/v3/` (+ `vendor/`, `lib/` served from V2 by URL) | same; `/cockpit` root untouched | `tests/test_cockpit_v3_frontend.py` (11) |

**V3 review activation (owner-authorized, done 2026-09-05 ~13:05 America/Chicago):** main fast-forwarded to this branch; drop-in `~/.config/systemd/user/maez-web.service.d/cockpit-v3.conf` (`Environment=MAEZ_COCKPIT_V3=1`); `systemctl --user daemon-reload && systemctl --user restart maez-web.service`. The Maez daemon was not restarted (MainPID 343308 before and after). Live checks: `/cockpit` byte-identical to V2; `/cockpit/v3/` byte-identical to `web/cockpit/v3/index.html` and its JSX compiles as served; vendor and lib routes 200, `/cockpit/v3/lib/index.html` 404; `/api/v3/cockpit/{life,turns,bodies}` 200; web log 0 errors. Slice-1 prediction held: `processes.web.pid` real, `file_process` went from 82 `file_only` warnings to 82 `in_sync` + 5 `process_only`; `flags.in_process` reports `daemon_reported` (8 in_sync, 6 unset_both, 1 process_only); daemon exec-time env reads `unavailable` and is labelled so. Bodies: linux_host connected/host_verified (web_search wired, remote witnessed at 14:44Z from a real searxng exchange; fetch_url wired, remote `failed`), jetson staged/code_read, presto unknown/code_read, two simulators, all five validate clean.

Two defects the live data exposed were repaired and re-deployed the same session: heartbeat rows dominated the timeline (collapsed into witnessed runs with counts), and Delivery/Recognition rows never joined a turn because `percept_trace_id` is a Telegram update id (joined by `percept_text_sha256 == sha256(user_text)` within 15 minutes of the turn).

Revert: remove the drop-in, `systemctl --user daemon-reload`, restart `maez-web.service` at a natural moment. With the flag unset every V3 path is 404.

**Body v1 (authorized later on 2026-09-05, landed in the worktree):** `core/body/contract.py` (vocabularies, builders, `validate_manifest`, `validate_event`, `remote_reachability_from_exchanges`, `BodyAdapter` protocol), `core/body/adapters/linux_host.py` (composes runtime services, body probes, latest proprioception sample read-only, own runtime presence, probe-verified web manifest, the full `ACTION_TIERS` inventory, dated external exchanges), `core/body/adapters/staged.py` (Jetson `staged`, Presto `unknown`, both `attestation: code_read`), `core/body/adapters/simulator.py` (Reachy Mini and MicroDuck simulators: every action `simulated`, `live_path: false`, ADR 0029 envelopes, `rehearse()` receipts without executing), `core/cockpit/bodies.py` → `GET /api/v3/cockpit/bodies`, and the V3 Bodies room. Tests: `tests/test_body_v1_contract.py` (18). No body is admitted to live cognition; no live transport is opened; physical actuation has no live path anywhere.

Not built in this branch, by ruling: no V3 mutation endpoint; Actions & Approvals read-only; no live body admission; Formation, Recognition, Candidate Delivery, soul, memory selection, dreams, authority rules, canonical stores and runtime configuration untouched.

**Remaining slices, each its own approval:**

1. ~~Instrument fixes in `core/cockpit/state.py`~~ — landed (slice 1).
2. ~~Life read model~~ — landed as `/api/v3/cockpit/life` (slice 2).
3. ~~Reply Inspector read model~~ — landed as `/api/v3/cockpit/turn/<trace_id>` (slice 3).
4. ~~Now view + shell~~ — landed as `web/cockpit/v3/` behind `MAEZ_COCKPIT_V3` (slice 4). V2's E1/E2/E6/E12 literals are untouched in V2 by design; V3 carries none of them.
5. **Approvals unification**: waits for the core builder's C2–C5 authority audit. Until then V3 renders Actions & Approvals read-only and carries no mutation endpoint. Dream approve is already parked (`d0433f1`); the replacement transition is deliberately not guessed here.
6. **Body v1**: `core/body/contract.py` (dataclasses + envelope + adapter protocol), `adapters/linux_host.py` composing the five existing modules, `adapters/simulator.py`; Jetson/Presto adapters as `staged`; `/api/v2/cockpit/bodies`; Bodies page. No physical actuation path.

Predicted effect of the whole: the owner answers the seven questions from Now in under five seconds with every statement marked witnessed/derived/unknown, and the cockpit stops asserting anything no instrument produced.
