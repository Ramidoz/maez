# Digital-native body — census against the organ table (read-only)

**Handoff 2026-09-02.** Codex proposed a twelve-organ view of a digital-native
body plus a "cognitive ancestry" idea. Before adopting any of it, this is what
the repository actually contains — anatomy, not aspiration. Every row cites a
construct, not a claim. Nothing was changed.

State legend: **LIVE** (wired, flag on) · **DORMANT** (built, gated off or
awaiting birth) · **EMBRYONIC** (partial, shape present) · **ABSENT**.

| organ | state | what exists (anchors) | what does not |
|---|---|---|---|
| **Sensorium** | EMBRYONIC | `core/cognition/world_window.py` (`WindowDelta`, changed-since-last), `perception_snapshot` (CPU/RAM/GPU/thermal), `core/body/{active_window,atspi,ocr}_sensor.py`, `core/information_limb/{github,calendar,reddit}*` | filesystem/process/socket/service **events**; sensing is polled snapshots, mostly narrated into prose |
| **Proprioception** | LIVE | `core/body/runtime_presence.py` (own presence, 2026-09-01), `core/cognition/body_evidence.py` (this-turn body packet), `core/infra/runtime_services.py` (`maez_runtime_services.v0#current`), self-card, `Runtime brain confirmed` at startup, `core/capability_registry.py` | memory-pressure / latency as felt state; loaded-capability *change* detection |
| **Spatial sense** (machine topology) | ABSENT | — | any process→file→service→port→device graph. Nothing in `core/` or `daemon/` models topology |
| **Hands / motor** | LIVE, rail-gated | `core/actions/{action_engine,action_identity,command_decomposer,destructive_snapshot,shell_failure_detector,tool_loop}.py`, `core/decision/decision_pipeline.py` (S7 escalation), `core/safety/synthesis_role.py` (speaking stage has no action authority) | **typed** file/process/app/network operations — actuation is still shell-shaped with rails around it |
| **Attention** | LIVE (idle) | `core/cognition/salience_broker.py`, doorman (`doorman_verdict … skip_nothing_salient`), `perception_signature_gate` | event-driven interrupts; attention is cycle-polled, not subscribed |
| **Homeostasis** | EMBRYONIC / DORMANT | `core/health/metacognitive_watchdog.py`, `threshold_alerts`, `disk_check`; metabolic constitution in `core/cockpit/{state,flags,memory_room}.py` (A12, dormant until birth per project memory) | workload movement, pressure-driven activity reduction |
| **Immune** | LIVE | `core/safety/*` (injection_patterns, output_command_guard, self_claim_audit, premise_audit, canaries, owner_trust, clinical_boundary), `core/cognition/grounding_shadow.py` (support gate), `core/cognition/delivered_origin.py` (authorship typing), trust tiers / provenance on memory rows | rollback as an integrity reflex; anomaly detection beyond pattern lists — **2026-09-03: "self-repair as an organ" struck from this gap; see the roadmap correction** |
| **Skill acquisition** | EMBRYONIC | `scripts/capability_{plan_next,orchestrate,mark_completed,queue_list}.py`, learned routing prior `core/routing/observation/priors.py` (Slice 1 merged, dormant) | discover→inspect contract→sandbox→acquire as a runtime loop |
| **Simulation** | EMBRYONIC | `core/actions/destructive_snapshot.py` (snapshot before destructive action) | rehearsal of actions in a sandbox before the real body moves |
| **Cognitive proprioception** | EMBRYONIC, **seam-by-seam** | `evidence_ancestry.py` (recall→delivery), `prompt_delivery_receipt.py` (selection→prompt, both frames), `speech_transition.py` (chosen→delivered→remembered), `dream_input_ancestry.py`, `self_nomination.py` receipts, `recovery_aperture.py`, `support_gate_intervention` spans, `runtime_presence.py` | **a pass-level node.** No `pass_id`, no parent links, no input/output artifact hash per inference. `core/routing/brain_gateway.py` already emits `brain_gateway_event` for *every* brain call — purpose, priority, wait, preemption — i.e. the chokepoint exists and records **scheduling, not lineage** |
| **Multiple surfaces** | LIVE | `skills/surface/{platform_base,telegram_adapter,maez_adapter,session}.py`, `skills/web_interface.py`, voice | — (this one is largely as described) |
| **Embodiment bridge** | EMBRYONIC | `core/body/jetson_{presence,presence_store,face_facts}.py`, camera presence state | per project memory: Slice A + B0 witnessed; content-light labels cross; models emit labels, host owns soul |

## What the census says that the table did not

1. **Cognitive proprioception is not one organ. It is a set of seams, and they
   failed separately this week.** Recall→delivery, selection→prompt,
   chosen→delivered, delivered→remembered, gate→render coordinates, and own
   runtime presence each needed their own receipt and their own witness. A
   single "cognitive proprioception" row understates what was learned: the
   lineage has to be preserved **at every crossing**, not summarised once.

2. **The chokepoint for pass-level ancestry already exists.** Every inference
   goes through `brain_gateway`, which already stamps a typed event. Adding
   identity and lineage there is *connecting* existing receipts, not inventing a
   system. This is the bounded gap.

3. **Topology is the only truly absent organ.** Everything else has at least a
   shape.

4. **Actuation is not the next leap.** The standing doctrine is *rails before
   hands*, *proprioception before affordance*, *feeling precedes trying*. The
   table bundles "machine topology + event-native perception + typed actuation"
   as one step; perception and topology come first, actuation later, and
   separately.

## Where Codex's proposal is right, and where it needs the week's discipline

- **"Hashes establish truth; learned representations provide recall."** Right —
  and incomplete. The recall layer is exactly where *the substrate decides what
  counts* lives. C0/C1 established the rule: **fix the aperture first, make
  selection the swappable part behind it.** Any learned-latent navigation over
  cognitive ancestry inherits that rule unchanged.

- **"Do not start at hidden activations."** Right. A Qwen latent is not evidence
  about a future brain. The immutable layer is prompt/output/evidence hashes;
  anything deeper is research, and *labels prove shape, not support*.

- **"Store the lineage of cognition, not pretend a hash is cognition."** Right,
  and it is the same sentence as *coverage without identity is measurement;
  coverage with identity is provenance*.

- **The six-investigation research program.** Worth doing — **with fetched
  sources, not recall.** One cited paper is a 2026 arXiv id; project memory marks
  26xx arXiv as UNVERIFIED, and the standing rule is *verify provider/policy
  before build* and *borrow shapes, not their constraints*. Not started here.

- **Fable 5.1 release claims.** This document is being written by that model;
  the specific context/output figures come from Codex's citation and are not
  independently verified from inside the session.

## Recommended next lineage (proposal, not authorization)

> **Cognitive ancestry, Phase 1 — inference-pass nodes at the brain gateway.
> Instrumentation only.**

For every brain call: `pass_id`, `parent_pass_ids` (the turn's prior passes),
`purpose` (already there), runtime instance id (now exists), model identity as
the *server* reports it (not the config label — the three-name discrepancy is on
record), input artifact hash, evidence ids/hashes already carried by the
delivery receipts, body-state hash, sampling parameters, output artifact hash,
timestamps. Persisted to the turn trace as a sequence, exactly as
`prompt_delivery_receipts` is.

Why this one: it closes the single absent piece of the organ that is otherwise
most built; it changes **no model-visible byte**, so it does not disturb the
paused Stage-2 epoch or any pending witness; and it is prerequisite to any
"why did I start thinking this?" walk — which is the question Phase 2B-C1 will
need answered before recognition is designed.

What it is not: not a memory architecture, not a retriever, not a latent, not a
prompt change. The falsifier for the whole lineage is the one this week earned:
**every hash names the artifact its label claims, every offset carries its
frame, and no pass can be attributed to a route nothing recorded.**

## Standing order — unchanged by this census

Runtime-presence witness pending on a natural boundary (not manufactured).
Stage 2 paused; Epoch 2 from zero. Support-gate Attempt 2 armed. C0 on,
non-cognitive, ungraded. Formation off. C1 undesigned. Judge latency queued.
Dream lineage stopped.


---

## 2026-09-03 — one gap in this census is not a build item

Owner ruling `2026-09-03-body-roadmap-correction-no-self-improvement-loop.md`. Under the
embryo doctrine this census's *what does not exist* column reads as a pre-birth build
list, so one entry is corrected rather than left to be built by inheritance.

The Immune row listed **"rollback/self-repair as an organ."** Those are two different
things:

- **Rollback** is a legal integrity reflex — restoring a state the organism was already
  in. It stays on the list.
- **Self-repair as an organ** is not. An organ that repairs Maez whenever a condition
  fires encodes a developmental objective the substrate has no business holding.

> **Restoration may be automatic. Alteration may not.**

Nothing else in the census changes; it remains the read-only anatomy record it was.
