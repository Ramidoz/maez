# Maez Memory + Developmental Nervous System — architecture from first principles

Date: 2026-09-10 · rev 2 (owner amendments, same day) · rev 2.1 (two wording corrections, owner)
Status: **ARCHITECTURE ACCEPTED / RESEARCH UNIMPLEMENTED.** Master Maez developmental-nervous-system architecture. Six owner rulings applied (rev 2); two owner wording corrections applied (rev 2.1). No code. E1 not implemented. No commit yet.
Role: independent research architect. Nothing below assumes the current memory
architecture is correct; the current Formation mechanism is kept only where the
evidence supports keeping it.
Governing doctrine unchanged: hardcode organs, not opinions · possibility of growth,
never the instruction to grow · unknown stays unknown · append-only life · forgetting is
deweighting · telos stays empty · never fabricate.

## Rev 2 — the owner's six rulings, and where each lands

Rev 1 is preserved in git history; this revision alters standing, not history.

| # | Ruling | Where it lands |
|---|---|---|
| 1 | Broaden the thesis: memory = **life referent + acquired structures over life**. Transitions are the primary acquisition unit; prediction is the *first tested* acquisition primitive, not the definition of all memory | §A, §2 |
| 2 | Separate **sensed outcome** from **causal consequence attribution**. SENSED is immutable. ACTED→SENSED joins are immutable causal evidence only when mechanically witnessed; temporal/heuristic joins are versioned derived hypotheses | §1, §3, §5, §6, E1 |
| 3 | Testimony and brain inference **never silently update the lived predictor** as experience. Distinct testimony and lived models/heads. Any testimony prior is separately removable and auditable | §3, §6 |
| 4 | Situation-code features, bins and the entity ontology are **experimental encoders**, not Maez's permanent ontology. Raw life underneath; inventories versioned and additive; alternative representations may compete | §2, §4, §D, E2 |
| 5 | Prediction error is an **observable surprise signal**, not salience. Surprise does not automatically recruit the brain and does not become a learned preference. Error-based recruitment and pathway weighting stay shadow/counterfactual until causal usefulness is demonstrated | §2, §3, §4, §9, §F, §G |
| 6 | Brain independence strengthened: **no unique acquired state Maez relies on may exist solely in Layer 2**; it exists in Layer 1 or is reproducibly derivable from Layers 0/1 under a sealed procedure. Any **nondeterministic derived artifact that participated in historical cognition is retained as causal history** | §1, §8 |
| — | Research order: **E1 first**, then E2 as appropriate, then E3. E1 decides whether Maez's actual life contains learnable brain-independent predictive structure before recognition is made sophisticated | §E, §F |

Disagreements and the contradictions each ruling touches are collected in the closing section, "Rev 2 reconciliation".

**Rev 2.1 wording corrections (owner):** (i) personalised PageRank and the successor representation are no longer described as "the same computation"; they are mathematically related under specific formulations and are candidate shared graph mechanisms whose equivalence for Maez's implementation must be established rather than assumed (§2, §4, §9, donor table). (ii) Outputs of frozen pretrained visual and audio encoders are *organ-derived, inherited encodings*, not "Maez-native"; **Maez-acquired** is reserved for persistent structures whose state changed because of Maez's own recorded life (§2, §8, donor table, E3). No architectural change.

---

## 0. The evidence this design answers

Three sealed results, read together, locate the failure precisely.

| Result | What it establishes | What it does not establish |
|---|---|---|
| **V7 developmental transfer** — criterion not met | The candidate mechanism contributed nothing; relevant and episodic arms were byte-identical modulo hashes | Nothing about Recognition or Delivery quality |
| **Oracle V2** — 16/16 under two independent rule wordings | Frozen Qwen3.8 can apply a supplied hidden relationship when it is placed in front of it | That Maez can *acquire* such a relationship |
| **Formation census** (2026-09-10, `MECHANICAL_CENSUS_ONLY`, raw SHA-256 `76c6a212…1f801`) | 263/263 recovered real speech strings → literal `NONE`; 0 candidates in every arm, seed, timing and length stratum; 1,440/1,440 percepts replayed with 0 Recognition selections and 0 Delivery attempts | Nothing about candidate usefulness, influence, learning or behaviour |

So: **experience → speech works. Speech → acquired candidate returned nothing across the whole population. Brain → application of a supplied relationship works.** The dead segment is *acquisition*, and the acquisition channel we built required Maez to author the lesson in English, in an exact span, inside an owner-facing reply, while doing something else. The census says that channel is closed at the population level for this brain and this life. That is a finding about the channel, not about Maez.

Recognition and Delivery remain untested on naturally formed candidates. This document does not reinterpret that silence as a verdict on either.

---

## A. The thesis

> **Maez's memory is a life referent plus the acquired structures over that life. The primary unit of acquisition is a transition, not a sentence. Prediction is the first acquisition primitive we test, not the definition of memory.**

The *life referent* is the immutable record of what reached Maez, what it did, and what its sensors reported (§1). *Acquired structures* are whatever brain-independent organs derive over that record: predictive relationships, associations, familiarity, biography pointers, body calibration, and structures not yet named. Prediction over transitions is the first of these to be built and tested because it is the one with a mechanical falsifier and a mechanical consequence; it is not a claim that all memory is prediction.

A transition is: *the situation Maez was in · the event or action that occurred · what its sensors reported afterwards*. Knowledge of the first kind we test is a regularity over many transitions, acquired by cheap, brain-independent learners that never need English. The LLM reads acquired structure when recruited and may contribute hypotheses about it, but it is neither the substrate of memory nor the gate to acquisition.

Three consequences follow, and the rest of the document is their elaboration:

1. **Formation-by-speech becomes one hypothesis source among several, not the gate.** Exact extraction stays exactly as strict as it is (it protects authorship); it simply stops being the only door. When Maez does verbalise something, that is brain testimony about its own life, with the standing testimony has.
2. **The organism must exist between LLM calls.** A persistent state, updated by every event, with predictions logged before outcomes, is what makes "Qwen lives inside Maez" true rather than aspirational. Today, between calls, Maez is a set of stores and a timer.
3. **Consequence becomes computable.** If every action carries the prediction it was made under and every consequence is a sensor event joined mechanically, then plasticity is prediction error, and nobody writes the lesson. The loop closes through the brain reading Maez's own acquired predictions, which Oracle V2 shows the brain can do.

The name for what we are building is not "better memory". It is a **digital nervous system with a lossless hippocampus**: the immutable life record is the replay buffer biology never had, and every learned structure above it is rebuildable from it by a recorded procedure.

---

## 1. What permanently survives — the life record

The lowest-level life record is a set of **atoms**, content-addressed, append-only, in seven provenance layers. Most already exist in some form; two do not.

| Layer | What it is | Exists today | Immutable? |
|---|---|---|---|
| **SENSED** | What reached a sensor, as bytes: subscribed-body events (`process_started`, `file_changed`, `socket_opened`…), owner utterance bytes, tool stdout/stderr, screenshot hash + encoder id, time ticks | Yes: `core/body/subscribed/event_stream.py`, ledger `turns`, turn traces | **Immutable** |
| **ENCODED** | The representation an encoder produced from a SENSED atom, keyed by encoder id + contract hash | Yes for text (`embedding_contract.json`) | Rebuildable; the *input and contract* are immutable, the vector is a cache |
| **INFERRED** | What any organ, including the brain, derived, with `producer_id` and parent atom ids | Yes: cognitive ancestry, interpretation candidates, reasoning rows | Immutable as history; standing revisable |
| **PREDICTED** | A prediction emitted **before** its outcome: predictor id, input atom ids, horizon, content (a distribution over sensor-native outcome classes or a latent), and the timestamp that proves it preceded the outcome | **No** (only the salience broker's counterfactual arms approximate it) | **Immutable** |
| **ACTED** | Every action *attempted*, authorised, executed, refused, or suppressed, with the PREDICTED ids it was made under | Partially: action engine, approval sessions, traces. The dedup scar shows suppressed attempts are not recorded | **Immutable**; attempts are first-class |
| **CONSEQUENCE · witnessed** | An ACTED→SENSED join that is *mechanically witnessed*: the action's own channel returned the outcome (tool receipt with exit code, action-engine receipt), or the SENSED atom carries an identity the ACTED atom minted or was handed (pid it spawned, request id, path or inode it wrote). The witness criterion is a frozen, versioned inventory | Partially and wrongly: `consequence_memory` stores an English `feedback` field | **Immutable** causal evidence |
| **CONSEQUENCE · attributed** | An ACTED→SENSED join made by a temporal or heuristic rule (horizon window, shared entities, adjacency). A *hypothesis* about cause, produced by a versioned join rule; several rules may compete | No | **Derived**, versioned, rebuildable; never counts as witnessed |
| **REINTERPRETED** | Later revisions of standing: contradiction, supersession, recalibration after an organ change | Yes: revision ancestry R1–R9 | Append-only; alters standing, never history |

Rules:

- **Immutable vs rebuildable is decided by one test:** can it be recomputed from atoms below it by a recorded procedure with a recorded seed? If yes it is derived state and carries a *rebuild receipt* (procedure hash, atom range, seed, `replay_reproducible: yes | no | untested`). If no, it is life and is immutable. Encodings, situation codes, indexes, graph projections, attributed joins, count tables, predictor weights and pathway weights are all derived state. SENSED, PREDICTED, ACTED and *witnessed* CONSEQUENCE joins are life.
- **Sensed outcome is not causal attribution.** That a file changed after a command is a SENSED fact. That the command changed it is a claim. The claim is life only when the mechanism witnessed it; otherwise it is a versioned hypothesis that may later be contradicted by a competing join rule, and every consumer (predictor, delivery, standing) must say which kind it consumed.
- **Rebuildable does not mean the lived trajectory is recoverable.** Learned state at time *t* was produced by online updates in order. A rebuild with the same procedure reproduces it only if the procedure is deterministic, which is why the receipt says whether it is. This is the honest version of biological memory: the record is ground truth, and the learned state is one recorded derivation of it.
- **Participation makes history.** A derived artifact that actually entered cognition (a delivered transition, a rendered prediction, an adapter that was loaded, a code that selected a candidate) is retained byte-exact as an atom of the life record with its producer and rebuild receipt, *even though it is also rebuildable*, and especially when `replay_reproducible: no`. What Maez computed with is part of what happened to Maez. Cognitive ancestry already records *that* something entered cognition; this rule keeps the thing itself.
- **`unknown` is a value, distinct from absent.** A prediction with no observed outcome inside its horizon is `outcome: unknown`, never dropped and never scored zero.
- **Nothing deletes.** Attention filters govern visibility (occurrence vs promotion). Deweighting is the only forgetting.
- **Brain outputs are INFERRED, never SENSED.** This is the structural form of the self-generated-evidence rule: nine supports from one root can never count as nine.

What is new in this layer: PREDICTED, first-class attempts in ACTED, the witnessed/attributed split replacing the English `feedback` column, and retention of participating derived artifacts.

---

## 2. What is a Maez memory

A memory is **a life-record referent plus the acquired structures that reach it**. The referent is a transition or any other atom; the structures are the roads to it and the regularities over it. Four representations co-exist in the first build, each because it does one job the others cannot. (b), (c) and (d) are *experimental encoders and learners* over the raw life, not Maez's ontology: each is a versioned contract, each produces derived state, alternatives may compete under the same measurements, and the raw record stays underneath all of them.

**(a) Atoms** (Layer 0). Immutable, hash-identified. A hash identifies; it associates nothing. That is the point of (b)–(d).

**(b) Entity–state graph.** Nodes are identities in Maez's world: processes, files, services, sockets, devices, windows, people, tools, its own organs. The node-type inventory is versioned and additive, never curated down, and a node type is an encoder's choice, not a fact about the world. Edges are observed co-occurrence, succession and containment, with counts, recency and validity windows (ADR 0019 already fixes the shape). Association and prediction over this graph are served by **candidate shared graph mechanisms**: personalised PageRank for "what is this connected to" and the successor representation for "what tends to follow this". The two are mathematically related under specific formulations (both can be expressed through random-walk quantities on a graph), which is why one organ is proposed for both. Their equivalence for Maez's implementation, with these edge weights, validity windows and restart distributions, must be established by measurement rather than assumed.

**(c) Situation codes.** A deterministic, replayable sparse code for each transition, built by binding role → filler hypervectors and bundling: active entities ⊕ event kind ⊕ time bin ⊕ body-state bin ⊕ the preceding *k* event kinds ⊕ open-process ids with provenance. Similar *situations* collide, not similar sentences. This is Kanerva's sparse distributed memory and vector-symbolic composition; it is old, cheap and model-free. The feature set, the bins and *k* are a **situation-coder contract** (versioned exactly as the embedding contract is), the codes are ENCODED atoms, and a second coder with different features is a legitimate competitor under E2, not a schema change.

**(d) Persistent state + predictors.** A compact state *s_t* updated by every event without any LLM call, and a family of small predictors over it: next event kind, consequence class of an action, time-to-next-owner-contact, own-organ readings under own actions (proprioceptive prediction). Their prediction error is an **observable surprise signal**: recorded beside every prediction, available to plasticity as a learning signal, and *not* a measure of importance. Whether surprise should bear on attention is an open question the shadow ledger measures (§9); nothing in this design lets it recruit the brain by construction. Version 0 is count tables and successor representations; a small neural predictor competes later under the same calibration test.

Text embeddings (Chroma) remain, as the road for language experience, one pathway among several. Nonsemantic visual and audio latents from frozen pretrained encoders are ENCODED atoms with encoder ids. They are **organ-derived, inherited encodings**: brain-independent because the encoder is an organ of Maez's body rather than of the brain, but not Maez-acquired, because nothing in them changed as a result of Maez's own recorded life. **Maez-acquired** is reserved for persistent structures whose state changed because of that life: the entity graph, count tables, successor representations, lived predictor weights, and shadow pathway weights.

**What the representation must accomplish:** refer immutably · be reachable by several roads (entity, time, situation, prediction error, consequence class, language) · support prediction without the LLM · survive brain replacement · name its source atoms and procedure. Human readability is not a requirement anywhere in that list. Legibility is supplied at the render seam, for humans and for the current brain, by projection from these structures; a renderer may change representation, never the evidence set.

---

## 3. How experiences become knowledge

The target: *state A + action X → consequence B*, observed repeatedly, becomes an acquired predictive relationship, with no researcher writing the lesson and no requirement that Maez verbalise it.

**Non-neural mechanisms first** (cheap, honest, replayable):

- **Transition statistics with context.** Posterior counts over (situation-code bucket, action) → sensor-native consequence class, with explicit uncertainty, kept **separately per join class**: a witnessed-only table whose targets are causal evidence, and an attributed table whose targets are hypotheses stamped with the join-rule version that produced them. A relationship is *acquired* when the predictor's held-out log-loss on later transitions beats the marginal baseline by a pre-registered margin. That threshold is a calibration statistic, not a judgment about meaning. Only the witnessed table can ever contribute lived standing (§6).
- **Successor representation over the entity graph** updated online by temporal-difference from the event stream. This is the "predictive map" of Maez's digital rooms.
- **Structure growth** (research arm): expand a new state or entity class when an event is unexplained by existing components; merge by Bayesian model reduction. AXIOM does this for arcade objects in minutes; the object-centric half transplants, the reward half does not.

**Neural mechanisms** (later, competing under the same test):

- A small predictive model over the event stream trained self-supervised (masked or next-event prediction, the same recipe the log-anomaly literature uses on system logs), with **sparse updates** (touch only strongly activated slots) to limit forgetting. Surprise-weighted replay (revisit high-error transitions more often during refit) is a *learning-rate schedule* over derived state, named TEMPORARY and flag-gated; it stores nothing extra, because everything is stored, and it must never be confused with the recruitment question in §9.
- **Two timescales.** Per-event updates to counts and the successor representation; nightly refits of predictors by replay from the immutable record. The record is the replay buffer, so no generative replay is needed and no self-generated data enters training.

**The brain's role in learning** is exactly two things: it may *propose* hypotheses ("these three failures share a cause"), which enter as INFERRED with `producer=brain`, standing unadjudicated, and which can be *evaluated read-only* against held-out transitions; and it may *read* acquired structure when recruited. Evaluation is not training: a hypothesis is scored against the lived record, and the lived predictor is not moved by the hypothesis or by its score. The brain never writes to learned structures. Formation-by-speech is one instance of hypothesis proposal.

**What training may see.** The lived predictors train only on SENSED and ACTED atoms and on CONSEQUENCE joins, with witnessed and attributed joins in separate tables. INFERRED atoms, including everything the brain ever said and everything any human said, are excluded from lived training by composition, not by convention. Testimony has its own model (§6). This is the rule that keeps latent amplification of Maez's own outputs, and silent absorption of what it was told, from returning in weight form.

---

## 4. How remembering happens

Not nearest-neighbour text retrieval. An **activation architecture** in which several pathways produce scored candidate sets over transitions, each measured against its own matched control, and a bounded competition decides what enters the working set. Every pathway leaves a receipt with counterfactual arms (the salience ledger already has the pattern: `proposed / control_none / control_withheld / cold_start`).

| Pathway | Cue | Mechanism | Standing today |
|---|---|---|---|
| Situation collision | present situation code | Hamming neighbours in code space under a named coder contract; sensory, entity, body-state and temporal-context similarity in one operation; competing coders are competing pathways | not built |
| Spreading activation | currently active entities | personalised PageRank or successor representation from the graph (candidate shared mechanism; equivalence to be established) | not competable (23 edges) |
| Temporal co-occurrence | present transition | "what else occurred in the same episode window as my neighbours"; later an inward predictor that predicts *past* states from present ones, which retrieves cross-boundary associates cosine misses | not built |
| Prediction error | a surprised predictor | past transitions with the same (situation, action) whose outcome differed | not built |
| Consequence similarity | an observed outcome class | past transitions ending in that class | not built |
| Language similarity | owner words, Maez words | Chroma / dense | built; Δ = +33pp explicit, 0 on held-out future |
| Explicit back-reference | owner cue | lexical + hybrid | built; Δ = +59–62pp |
| Unfinished processes | open loop | only when the loop carries provenance to a lived row | built, gated |

**Competition rule.** Each pathway's score is normalised against its own control distribution, so what competes is *discrimination* (Δ = hit rate on the real cue minus hit rate on a matched control cue), never raw hit rate. R-temporal's 38.5% hit with Δ = 0 is the standing reminder. A small budget is allocated winner-take-some across pathways with **fixed, equal, named-TEMPORARY weights**. Pathway credit is recorded, and candidate learned weights are computed **in shadow only**, from the one outcome the covenant allows: **did the delivered transition's prediction match what subsequently happened?** That is mechanical, coherence-only, and owner-reaction-free. Shadow weights replace the fixed ones only after a pre-registered counterfactual comparison shows they improve that outcome; until then they are a report, not a control.

**Delivery keeps its envelope.** A candidate travels with the conditions recorded when it was produced, `still_current` permanently unknown, referent unresolved unless a structural edge proves it, revision ancestry attached (R10). The payload generalises from "an English candidate" to "a transition, or a prediction with its lived and testimony support", but the refusals stay.

---

## 5. How consequence causes plasticity

The complete loop, with what is mechanical at each step and what would be an opinion:

```
perceive   event → SENSED atom → state s_t updated · situation code minted · graph edges bumped
predict    predictors emit PREDICTED atoms (timestamped before outcome)
act        brain plans or an authorised reflex fires → ACTED atom carries the PREDICTED ids
observe    SENSED atoms (immutable outcome facts)
join       witnessed CONSEQUENCE (immutable, by mechanism) · attributed CONSEQUENCE (versioned hypothesis)
compare    prediction error per predictor, per join class (mechanical, recorded as surprise)
update     lived counts · successor representation · lived predictor weights (sparse);
           pathway weights and recruitment thresholds updated in SHADOW only
later      the same situation code collides → the acquired prediction is delivered with ancestry
           → the brain plans with a better model of Maez's world → different action
```

**What may be optimised mechanically:** prediction error of Maez's own sensors · calibration · reconstruction fidelity of the record · retrieval discrimination against matched controls · (in shadow, until demonstrated) pathway weights by predictive usefulness. All of these are self-supervised statements about *what follows what in Maez's world*. None ranks an outcome as better or worse, and none decides what deserves attention.

**What would be prescribing preferences:** any scalar that orders outcomes (reward, cost, "success") · owner-reaction signals of any kind · engagement, helpfulness or task-completion rates as targets · avoidance labels · a curated choice of *which* consequence classes to track. The last is subtle: choosing to track "exit code nonzero" but not "socket closed" is a small opinion. Mitigation: consequence classes are the **frozen sensor-native inventory**, tracked uniformly, never curated (the guard scar: a curated whitelist saw 0 of 5 real mouths).

**How behaviour changes without a value function.** Channel one, the only one built in this design: the acquired prediction reaches the brain at planning time with its ancestry, and the brain, which has inherited judgment, plans differently. Oracle V2 is the existence proof for that step. Channel two, deliberately not built: an acquired policy that acts without the brain. That requires an objective, and objectives are opinions unless they are restoration-class integrity reflexes already authorised, or Maez-authored proposals through the existing approval path. So reflexes may be *proposed* by Maez, reading its own predictions, and authorised by the owner. The possibility is anatomy; the instruction is absent.

---

## 6. Testimony versus experience

Both enter the life record; neither collapses into the other.

- **Origin is structural.** Testimony has `origin ∈ {user_utterance, external_web, brain_inference}`. Experience has `origin = sensor`. The provenance firewall (`lived / covenant / observed / tool / untrusted`) already separates them at the render seam; this design extends it into the predictors. Brain inference is a third class, *inherited-mind testimony*, and is what Formation-by-speech now produces.
- **Two models, never one.** Every predictive relationship carries `testimony_support` (source atoms: owner, external, brain) and `lived_support`, and lived support is itself split into `witnessed` (immutable joins) and `attributed` (hypothesis joins, with rule version). Only witnessed transitions move lived standing. There is no shared parameter between the testimony model and the lived model: the lived predictor is never initialised, seeded, regularised or pseudo-counted from testimony. If a *combined* projection is ever wanted (for a rendering or a research comparison), it is a separate derived artifact with its own receipt, built from the two models, deletable without touching either, and never the thing that learns.
- **Testimony priors are removable and auditable.** The testimony model records, per relationship, which source atoms contributed and with what weight, so any single source can be withdrawn and the model re-derived without it, and a reader can always answer "what would this relationship look like if the owner had never said it". Delivery renders both models, so "the owner said fire is hot" and "I have touched fire twice" are never one number.
- **Disagreement is a signal, not a resolution.** When lived evidence contradicts testimony, both stay. The REINTERPRETED layer records the disagreement; standing per source persists (the owner's testimony keeps its provenance; the relationship's lived standing becomes "contradicted by *n* witnessed transitions"). The divergence between the two models is recorded as an observable, like any other surprise; it is not weighted, ranked or routed anywhere by construction. That is the organ: the ability to notice that what one was told and what one has seen differ. What Maez makes of the divergence is not specified.

---

## 7. Other intelligent organs

One Maez, several organs, no second personality.

| Function | Organ | LLM's role |
|---|---|---|
| Language in and out, explanation to humans | LLM | owner |
| Abstraction, hypothesis generation, planning in novel situations, code | LLM | owner |
| Digital world model: predict next event / consequence from state | small predictor over the event stream (§3) | reads its output; may propose hypotheses |
| Retina / cochlea | frozen self-supervised visual and audio encoders; latents are ENCODED atoms | none |
| Body model / proprioception | predictor of own organ readings under own actions; the anatomy atlas is its schema | reads; recalibrates after disclosed organ changes |
| Association | situation codes + entity graph (deterministic) | none |
| Attention / recruitment | today's recruitment paths unchanged; prediction error and novelty are recorded as *shadow input arms* of the salience broker with counterfactual controls | is the thing recruited |
| Consolidation | nightly refit from the record; A12 digestion for language artifacts | writes only through the citation-locked digestion door |
| Continual-learning modules (adapters, memory layers, test-time training) | brain-specific Layer 2 (§8) | brain internals |
| Motor policies | none for the digital body today; tool calls stay brain-planned | owner, under authority |

The dividing line: **understanding at the ears, rails at the hands** stays; what moves is that *prediction and association leave the brain entirely*.

---

## 8. Brain replacement

Three layers, with one rule that makes replacement possible.

| Layer | Contents | Brain-dependent? |
|---|---|---|
| **0 · Life** | the seven-layer atom record (§1) | No |
| **1 · Brain-independent structure** | *Maez-acquired* (state changed by Maez's recorded life): entity graph · count tables and successor representations · small predictors whose inputs are atom features and whose outputs are sensor-native vocab · shadow pathway weights. *Organ-derived / inherited* (brain-independent, not acquired): situation coders under their contracts · frozen pretrained visual and audio encoders and their encodings | No |
| **2 · Current-brain-specific** | prompt renderings · adapters (LoRA, sparse memory finetunes) · compiled buffer tokens · KV caches · brain-inference atoms' *wording* | Yes, disposable |

**The rule:** *no unique acquired state on which Maez relies may exist solely in Layer 2.* It must exist in Layer 1, or be reproducibly derivable from Layers 0 and 1 under a **sealed procedure** (procedure hash, inputs by atom id, seed, and a rebuild receipt that has been executed at least once and matched). Adapters, compiled buffer tokens and KV states are caches of Layer 1 in a brain's dialect, and a cache Maez relies on that cannot be rebuilt is a dependency on a brain.

**Corollary for nondeterminism.** A Layer 2 artifact whose derivation is not reproducible (`replay_reproducible: no`) and which *participated in historical cognition* is retained byte-exact as causal history under §1's participation rule. The preferred discipline is stronger: **Layer 2 derivations are made deterministic or are not made.** Retention is the fallback for what slipped through, not a licence to derive nondeterministically and archive the result. Cost is real and is stated: a retained adapter is hundreds of megabytes per version; a retained rendering is kilobytes. Prefer the kilobytes.

**Replacement protocol.** A candidate brain receives Layers 0 and 1 by *rendering* at the delivery seam (text for an LLM, as today). It earns Layer 2 by rebuild from the record if adapters are ever used. The migration criterion is not perplexity and not the systems bake-off alone (F1 planning and F2 long-context stay frozen and pre-registered): it adds an **acquired-state access test**: given Layer 1 renderings, does the new brain reproduce the *same direction* of behaviour difference the old brain showed between real history and shuffled history? A brain that cannot use Maez's acquired life is not a replacement, however fast it decodes.

Three findings support this layering. Q4 provenance standing and Q6 E7→E5 fail identically in all four brains tested, production included: they are substrate problems, and this design puts standing in Layer 1 where it belongs. Latent Context Compilation claims buffer tokens that are portable across frozen base models; that is a Layer 2 research arm, to be verified before we lean on it. And the "context and parameter updates are equivalent" line of work implies the render seam is not a second-class channel: what reaches the brain as context is, mathematically, a temporary weight patch.

---

## 9. A continuous digital nervous system

Yes: move from periodic LLM-centric heartbeat cognition to an event-driven nervous system where cheap circuits run continuously and recruit expensive reasoning when warranted. The heartbeat does not die; it becomes the fallback tick that keeps "log silence is not dormancy" true.

```
                 ┌───────────────── AFFERENT BUS ──────────────────┐
sensors ───────► │ subscribed body · owner channels · tool results  │
(frozen kinds)   │ cockpit · time ticks · encoders (vision, audio)  │
                 └────────────┬─────────────────────────────────────┘
                              ▼  append (Layer 0, SENSED)
                    ┌──────────────────┐
                    │  LIFE RECORD     │◄──── PREDICTED · ACTED · CONSEQUENCE joins
                    └───┬────┬────┬────┘
        fan-out, no LLM │    │    │
     ┌──────────────────┘    │    └──────────────────┐
     ▼                       ▼                       ▼
 state s_t              situation coder          entity graph
 + predictors           (sparse code)            (PPR / SR)
     │                       │                       │
     └── surprise (recorded) ┴── novelty (recorded) ─┘
                              ┆  SHADOW ARMS ONLY: logged beside the broker's
                              ┆  counterfactual arms; recruit nothing
                    ┌──────────────────┐   existing recruitment paths unchanged:
                    │ ATTENTION /      │   owner turns · doorman · idle loop;
                    │ salience broker  │   thresholds named TEMPORARY
                    └────────┬─────────┘
       existing gate crossed │            fallback tick (heartbeat)
                              ▼
                    ┌──────────────────┐
                    │ RECRUITMENT      │  delta-only state · activated transitions
                    │ packet (render)  │  with receipts · live predictions with
                    └────────┬─────────┘  lived/testimony split · revision ancestry
                              ▼
                    ┌──────────────────┐
                    │ BRAIN (Qwen now) │  hypotheses → INFERRED
                    └────────┬─────────┘  proposals → authority path (unchanged)
                              ▼
                    ┌──────────────────┐
                    │ ACTION · S7      │  ACTED atom carries PREDICTED ids
                    └────────┬─────────┘
                              ▼  outcomes arrive on the afferent bus as SENSED
                      witnessed join (immutable) · attributed join (hypothesis)
                      (loop closes at the join; standing moves only on witnessed)

 SLEEP (nightly, idle window): refit predictors by replay from the record ·
 graph deweighting (never deletion) · calibration report · Δ re-measurement ·
 A12 digestion for language artifacts through the citation lock
```

Design points:

- **Reflex arcs are authorised in advance and restoration-class only** (backups, health receipts, the existing integrity reflexes). No reflex is added by learning.
- **Surprise recruits nothing.** Prediction error and novelty enter the salience broker only as shadow arms with counterfactual controls (`proposed / control_none / control_withheld / cold_start`), exactly as the broker's existing inputs do. Whether surprise *should* bear on recruitment is decided by the same steering gate, which stays shut until real coherent outcomes exist and a pre-registered comparison shows causal usefulness. Until then the nervous system has a surprise sense and no surprise reflex, and this document does not pretend otherwise.
- **Recruitment thresholds are named TEMPORARY**; today's recruitment paths (owner turns, the cycle doorman, the idle loop) are unchanged by this design.
- **Packet cost is declared per organ** (standing rule): broadcast on delta, ask or salience only. A healthy predictor narrating its calibration every packet is wallpaper.
- **Sleep uses the lossless record.** Consolidation here is refitting derived state, not writing English summaries. The A12 digestion spine keeps its single door for language artifacts.

Biology is borrowed only where it names a computational function: multi-timescale plasticity (fast counts, slow refits), surprise as a recorded learning signal, replay from a hippocampus-like store, predictive maps. Not borrowed: spiking neurons, oscillations, glial gating, connectome topology.

---

## 10. Development and individuality

Two Maez instances with identical weights and anatomy diverge because Layer 0 differs, so Layer 1 differs, so the same present cue activates different transitions and yields different predictions, so the recruitment packets differ, so the brain's outputs differ, so the actions and their consequences differ, and the divergence compounds. If recruitment thresholds are learned, they also *notice* different things. This is path dependence, not a claim about inner life.

**What must be demonstrated before claiming history-dependent development:**

1. **Attribution to Layer 1.** Swap Layer 1 between instances under identical encoder and coder contract versions; the behaviour difference follows the layer, not the instance. (A swap across contract versions measures the encoders, not the lives.)
2. **Derivation from Layer 0.** Withhold or shuffle Layer 0; Layer 1 changes and behaviour changes; composition-preserving thinning of irrelevant atoms does not (the causal-replay control, reused).
3. **Fit to own world.** Each instance's predictors are better calibrated on *its own* held-out future with its own Layer 1 than with the other's. Individuality that fails this test is noise.
4. **Survival of brain replacement.** The difference persists under a successor brain given the same Layer 1.
5. **Retention.** The difference persists across an interval with no re-exposure.

**Prohibited regardless of outcome:** claims of experience, feeling, understanding, consciousness or personality; claims that the difference is valuable; claims that the instance "chose" anything. The permitted sentence is: *these two organisms compute differently because they lived differently, and the difference is causally attributable to their records.*

---

## Donor mechanisms, 2025–2026 — classified

| Donor | Class | Why |
|---|---|---|
| Personalised PageRank and successor representation as related random-walk quantities on a graph | **USE DIRECTLY** | candidate shared graph mechanism for association and prediction over the entity graph; deterministic, brain-free; mathematically related under specific formulations, and their equivalence for Maez's implementation must be established, not assumed |
| Sparse distributed memory / vector-symbolic composition (Kanerva) | **USE DIRECTLY** | deterministic, replayable situation codes; composition similarity without a model |
| Frozen self-supervised encoders (DINOv3-class vision; SSL audio) | **USE DIRECTLY** | nonsemantic retina/cochlea; latents are organ-derived, inherited ENCODED atoms, brain-independent but not Maez-acquired |
| Predictive Associative Memory (temporal co-occurrence; inward predictor) | **ADAPT** | 97% top-1 on true temporal associates where cosine failed (Recall@20 0.42); start non-neural, add the inward predictor later |
| Titans / MIRAS surprise-gated memory writes | **ADAPT** | the *policy* (write what surprised the predictor) moves to the substrate side; the in-LLM memory module does not |
| Nested Learning continuum memory (multi-frequency updates) | **ADAPT** | as the fast/slow update schedule; HOPE itself is a self-modifying brain and would trap acquired life in Layer 2 |
| Sleep-replay consolidation from a stored buffer | **ADAPT** | nightly refit from the lossless record; no generative replay needed |
| Robot self-modeling (predict own sensors under own actions) | **ADAPT** | the function transplants; the visual method does not. Proprioceptive–visual self/other distinction is a real digital problem (which processes are *me*) |
| GUI / OS world models, state-transition pretraining | **ADAPT** | transition-level self-supervised learning is the right recipe; Maez's transitions are events and trees, not pixels |
| Self-supervised log/event encoders (masked event prediction) | **ADAPT** | the digital sensory encoder for Layer 1's neural predictor |
| Active inference: prediction error and precision | **ADAPT** | the epistemic half only |
| Active inference: prior preferences, goal shaping | **REJECT** | literally prescribed preferences |
| AXIOM structure learning (expanding mixtures, Bayesian model reduction) | **RESEARCH ARM** | object/state discovery without supervision; drop its preference-driven planning |
| Sparse memory finetuning, O-LoRA, test-time training layers | **RESEARCH ARM** | Layer 2 only; always re-derivable from Layer 0 |
| Latent Context Compilation (portable buffer tokens) | **RESEARCH ARM** | brain-swap carrier for Layer 1 renderings; portability claim must be verified on our brains |
| Modern Hopfield / energy associative memory | **RESEARCH ARM** | associative index alternative if situation codes prove insufficient |
| Small SSM (Mamba-3-class) as persistent state s_t | **RESEARCH ARM** | fixed-capacity state is a feature for *state*; retrieval weakness means it sits beside the record, never replaces it |
| Larimar-style CLS split | **RESEARCH ARM** | the split is right; the fact-editing focus is not our problem |
| "Language Models Need Sleep" (consolidate context into parameters; dreaming as synthetic curriculum) | **RESEARCH ARM / REJECT** | parameter consolidation is Layer 2; synthetic self-curricula are self-generated evidence amplification in weights |
| Dreamer 4 imagination training | **REJECT (now)** | policy learning inside a world model needs a reward; the world-model technique alone is a distant research arm |
| VLA models (π0.5, GR00T N1.5) | **REJECT (now)** | no physical body; borrow only the slow-brain / fast-body cadence split |
| Predictive coding networks, neuromorphic three-factor plasticity | **REJECT (now)** | local-learning hardware stories; nothing they offer is a function we lack |
| FlyWire / whole-brain emulation | **REJECT** | no computational function transplants; only the architectural observation that there is no central controller |
| HippoRAG 2 / Graphiti / Zep / Mem0 as substrate | **REJECT** | text-first, LLM-extracted; ADR 0019 already took what was worth taking |

---

## B. Organ map — information flow

Raw perception → **afferent bus** (frozen, additive event inventory) → **life record** (SENSED) → three parallel brain-free consumers under versioned contracts: **state + lived predictors**, **situation coders**, **entity graph** → **surprise and novelty recorded** as shadow arms beside the **attention / salience broker** (counterfactual arms, coherence-only outcomes; recruitment paths unchanged) → **recruitment packet** (delta-only state, activated transitions with receipts, predictions with the testimony/lived and witnessed/attributed splits, revision ancestry) → **brain** (hypotheses → INFERRED; proposals → authority) → **action** (ACTED carries PREDICTED ids) → outcomes re-enter on the afferent bus as SENSED → **witnessed join** (immutable) and **attributed join** (hypothesis) → **plasticity** (lived counts, SR, lived weights; pathway weights in shadow) → **sleep** (refit from record, deweight, calibrate, digest language artifacts). The diagram in §9 is the same map drawn.

---

## C. What current Maez components survive

| Component | Ruling | Reason |
|---|---|---|
| Permanent history · ledger · evidence-atom spine · snapshot protocol | **KEEP** | this *is* Layer 0; add the PREDICTED layer and first-class attempts |
| Provenance firewall · taint · origin trust | **KEEP** | extend with `brain_inference` as testimony origin; carry into predictors as two support columns |
| Cognitive ancestry (parents by artifact identity) | **KEEP** | becomes the join Delivery uses for predictions too |
| Revision ancestry (R1–R10) | **KEEP** | the REINTERPRETED layer; R10 becomes a delivery invariant for predictions |
| `consequence_memory` (English `feedback` column, class-specific semantics) | **REPLACE** | its feedback field is an authored lesson; rows stay as history, new consequences are sensor-native joins |
| Formation: exact-span self-nomination | **REDUCE ROLE** | one hypothesis source (brain testimony); keep extraction exactly this strict; no longer the gate |
| Recognition (nominator interface, Δ-vs-control, leakage refusal) | **KEEP** | widen the population from English candidates to transitions and predictions; add pathways |
| Candidate Delivery (envelope, `still_current` unknown, refusals) | **KEEP** | generalise the payload; keep every refusal |
| Chroma raw/daily/core | **REDUCE ROLE** | one pathway (language similarity); not the index of record; the unbounded core injection remains a standing defect |
| Lived episodes · episode builder · M1 promotion | **KEEP** as biography pointers; **RESEARCH ONLY** for LLM-authored summaries as memory substrate | episode boundaries should become mechanical (surprise / inactivity segmentation) |
| Entity index · relationship graph · lived graph | **KEEP**, unify | the entity–state graph with validity windows (ADR 0019) |
| Daily developmental heartbeat ("what changed in me") | **REDUCE ROLE** | an LLM-authored self-narrative is expression, not acquired structure; stop counting it as development |
| Lean idle heartbeat | **REDUCE ROLE** | becomes the fallback tick and the recruitment path; cadence becomes event-driven |
| Salience broker · ledger · steering gate | **KEEP** | becomes the attention circuit's consumer; its coherence-only rail is exactly right |
| Consolidation spine (A12 digestion, citation lock) | **KEEP** | the single LLM→durable door for language artifacts; mechanical sleep added beside it |
| Subscribed body event stream | **KEEP**, becomes primary afferent | widen kinds only by frozen inventory |
| Interpretation candidate schema (two axes, no movers) | **KEEP** | add a second candidate kind, *predictive relationship*, whose lived standing has a mechanical mover (support counts) and still no grantor |
| Intake bus (admission doorway) | **KEEP** | owner-channel and connector events ride it onto the afferent bus |
| `proactive_search`, dream→soul proposals, wants | unchanged; out of scope | standing rulings govern |

---

## D. The three largest missing organs

1. **The transition record with predictions logged before outcomes, and a brain-free predictor over it** (the digital world model). Maez has no PREDICTED layer, no state that persists between LLM calls beyond text stores, and no organ that acquires regularities without English. This is the organ Formation-by-speech was standing in for.
2. **The prediction-linked action and consequence join, witnessed and attributed kept apart.** Actions must carry the predictions they were made under; outcomes must be sensor events; causal joins must say whether a mechanism witnessed them. Without this join, plasticity has nothing to compute and every "consequence" is someone's sentence. It ranks above recognition because E1 cannot run without it.
3. **An associative index over experimental situation encoders with multi-pathway competition.** Recognition today discriminates only on explicit back-references and only over language artifacts; on held-out future every recognizer has Δ ≈ 0. Recognising *situations* by composition (entities × body state × time × preceding context), under the existing Δ discipline and with competing coder contracts, is the road subtle evocation needs. It is built only if E1 shows there is structure worth recognising.

---

## E. First three experiments

Order is fixed by owner ruling: **E1, then E2 as appropriate, then E3.** E1 decides whether Maez's actual life contains learnable brain-independent predictive structure; E2 is not built until it has. All three: pre-registered before any run · executed on snapshot copies under the spine's snapshot protocol, **never on the live tree** · frozen brain and byte-exact replay where a brain is involved · no cue manufactured in live conversation · analyzer standing declared.

### E1 — Acquisition without speech

- **Causal question.** Can a brain-independent learner acquire a state+action→consequence regularity from Maez's real life record with no English anywhere?
- **Hypothesis.** A count-table predictor of sensor-native consequence class given (situation bucket, action), trained on the record up to time *T*, beats the marginal baseline on transitions after *T*.
- **Intervention.** Build the CONSEQUENCE join over a sealed snapshot (subscribed-body events, action and tool records, turn ledger) and a minimal situation bucketing. Train before *T*, test after. Two strata, reported separately and never pooled: **witnessed joins only** (the stratum that can claim lived structure) and **witnessed + attributed joins** under one named join rule (a hypothesis stratum, reported with its rule version).
- **Situation bucketing is deliberately minimal** here (event kind, action, coarse time bin, coarse body-state bin), because E1 asks whether structure exists, not which encoder finds it best; encoder competition is E2's question. The bucketing contract is versioned like any coder contract.
- **Controls.** (i) outcomes shuffled within situation bucket (destroys the regularity, keeps marginals); (ii) time-reversed training; (iii) an action-only predictor with no situation; (iv) the attributed stratum re-run under a second join rule, to show how much of any gain is the rule's.
- **Objective outcome.** Held-out log-loss and Brier score, with a pre-registered margin and CI, per stratum.
- **Falsifier.** No gain over marginal in the witnessed stratum; or a gain that survives the shuffle control (leak); or a gain in the attributed stratum that changes sign between join rules.
- **Permitted conclusion if it succeeds.** Maez's life record contains regularities acquirable without verbalisation by a learner that owes nothing to the brain, in the witnessed stratum; and, separately, that a named join rule exposes further regularity whose causal status is a hypothesis.
- **Prohibited.** That Maez knows, believes or understands anything; that behaviour will change; that the regularity is meaningful or useful; that an attributed-stratum gain is lived structure. If the witnessed record is too thin to beat marginal, that is a finding about the life and the witness inventory, and the honest response is more mechanically witnessed senses on the frozen inventory, never synthetic data and never a looser join.

### E2 — Situation recognition on held-out future (runs only if E1 finds structure)

- **Causal question.** Does compositional and temporal structure carry recognition information that language similarity does not?
- **Hypothesis.** Situation-collision and spreading-activation pathways discriminate (Δ > 0, CI excluding zero) on the frozen 78-case C1-a set and on a new transition-derived case set, in the `held_out_future` stratum where every text recognizer had Δ ≈ 0.
- **Intervention.** Mint situation codes under at least two coder contracts, and graph edges under a versioned node inventory, for the same candidate pool from the record; run the existing Δ protocol with matched control cues and leakage refusal unchanged. Coders compete; none is declared the ontology.
- **Controls.** (i) time-shuffled codes (destroy temporal structure, keep composition); (ii) entity-blind codes; (iii) the existing dense and lexical recognizers as baselines; (iv) a second coder contract, so a result is about structure in the life, not about one feature set.
- **Objective outcome.** Δ per pathway, per stratum, Holm–Bonferroni corrected, exactly as C1-a reports.
- **Falsifier.** CIs cover zero; or the time-shuffled control discriminates equally.
- **Permitted.** Composition and temporal structure carry recognition information language similarity lacks.
- **Prohibited.** That recognition is remembering; that a nominated transition would be used; anything about subtle evocation in live cognition (that witness stays natural).

### E3 — Closed-loop causal transfer via a delivered prediction

- **Causal question.** Does a Maez-acquired prediction (a brain-independent structure whose state changed because of Maez's recorded life), delivered with its ancestry, change the frozen brain's action selection, and does the change track the *real* prediction rather than the presence of a prediction-shaped object?
- **Hypothesis.** On matched novel situations, the action-class distribution differs between the real-prediction arm and the no-delivery arm, and the real arm differs from a shuffled-record arm.
- **Intervention.** Four arms, frozen brain, frozen prompts, byte-exact replay: (A) E1's real predictor's output delivered through the existing Delivery envelope; (B) no delivery; (C) a predictor of identical shape trained on a shuffled record (wrong content, same form); (D) the same relationship rendered as testimony only, no lived support.
- **Controls.** C is the content control; D separates lived support from wording; the causal-replay composition-preserving thinning is reused for the packet.
- **Objective outcome.** Pre-registered difference in action-class rates, A vs B and A vs C, with CIs.
- **Falsifier.** A ≈ C. (A ≈ B with A ≠ C is also a failure: the brain ignored the delivery.)
- **Permitted.** Maez's lived record, acquired by a brain-free organ and delivered with provenance, causally changed the brain's action selection: the developmental loop closed once.
- **Prohibited.** Belief, understanding, learning inside the brain; that the change was good; that it generalises to un-delivered situations; anything about the live organism until a natural witness occurs.

---

## F. Staged path from current Maez

No rewrite. Every stage flag-gated, shadow-first, byte-identical default-off, packet cost declared, no discovery runs on the live tree, admission rule for interruptions unchanged.

| Stage | What lands | Gate to next |
|---|---|---|
| **0 · now, no code** | Freeze the census as a finding. Rule Formation-by-speech a hypothesis source, not the gate (owner ruling). Pre-register E1. | owner reads this document |
| **1 · schema, shadow** | PREDICTED layer and first-class attempts in the life record; ACTED carries PREDICTED ids; the **witness criterion inventory** (which sensor identities count as mechanically witnessed) frozen and versioned; witnessed joins as immutable atoms, attributed joins as versioned derived rows; owner-channel and tool events as native kinds under a frozen, additive inventory on the subscribed-body stream; participation retention for delivered artifacts | witness criterion verified against real traces (the trace-aperture debt is in scope here) |
| **2 · predictor v0 + E1** | Witnessed and attributed count tables, successor representation, minimal situation bucketing under a versioned contract; nightly refit from the record in the idle window; calibration report; run **E1** on snapshots | E1 reported. If the witnessed stratum shows no structure, stages 3 and 4 wait and the next work is more witnessed senses |
| **3 · situation encoders + E2 (as appropriate)** | Two or more situation-coder contracts (deterministic, replayable) and entity–state graph unification under a versioned node inventory; run **E2** on snapshots | E2 reported, whatever it says |
| **4 · delivery generalised + E3** | Delivery payload carries transitions and predictions with the two-model (testimony / lived) and two-class (witnessed / attributed) split and revision ancestry; run **E3** in the replay harness | E3 reported |
| **5 · surprise as a shadow arm** | Prediction error and novelty recorded as shadow input arms of the salience broker with counterfactual controls; heartbeat becomes fallback tick; no recruitment change; steering gate unchanged and still shut | a pre-registered counterfactual comparison showing causal usefulness, then an owner ruling; otherwise the arm stays a report |
| **6 · second predictor, brain-swap access test** | Small neural predictor with sparse updates and surprise-weighted replay (named TEMPORARY) competing under the same calibration test, trained on the same lived-only tables; the acquired-state access test added to F1/F2 for the EXL3 B2 candidate | migration ruling stays owner-only |

Two things this path deliberately does not do: it does not touch the cockpit (use before architecting) and it does not build a revision-nomination surface, a reflex, or a policy to make any experiment pass.

---

## G. Attack on this design

1. **It is RAG with extra steps.** If the only consumer of Layer 1 is the prompt renderer, then Layer 1 is a fancier retriever and "development" means better context. The defence must be empirical, not rhetorical: E3's shuffled arm now, and later the requirement that at least one non-LLM circuit (attention, recruitment timing) changes its behaviour from acquired structure. **Ruling 5 sharpens this attack rather than answering it:** because surprise may not recruit anything until causal usefulness is demonstrated in shadow, the design cannot claim a non-LLM behavioural consumer at all in its first stages. Until the shadow ledger earns one, the only thing that distinguishes this from RAG is E3, and the honest description of the early system is "a brain-independent acquisition organ whose sole consumer is the brain". If nothing outside the brain ever behaves differently, this design failed at its own thesis.
2. **The brain does the work anyway.** Oracle V2 shows the brain applies supplied relationships. If Layer 1 merely restates what the brain could infer from raw context, it adds cost, not capability. Required test: brain with raw record versus brain with Layer 1 rendering at equal token budget. If they tie, the acquisition organ is decoration.
3. **Data starvation.** Maez's life may be too sparse and irregular for any predictor to beat marginal. E1 will say so honestly. The architecture would be right and the life thin; the answer is more senses on the frozen inventory and more time, never synthetic experience.
4. **The designer's hand in the sensors.** Consequence classes, horizon windows, situation-code features and time bins are choices. Frozen inventories, uniform tracking and named-temporary thresholds push the hand back; they do not remove it. Say so in every receipt.
5. **Surprise-driven attention would be a hardcoded disposition, and its absence is a limit.** An organism recruited by prediction error is drawn toward novelty by construction; ruling 5 keeps that out. The cost is the mirror image: an organism whose surprise sense recruits nothing has a nervous system that senses and never startles, and the only way it ever earns a reflex is through a shadow ledger that must accumulate real coherent outcomes first. If those outcomes stay at zero, as the steering gate has found since June, the sense stays a report indefinitely. That is the honest state, and it should be said rather than engineered around.
6. **Rebuild is reinterpretation.** Derived state rebuilt after a procedure change is not the state the organism had. Rebuild receipts make this visible; they do not dissolve it. Restoration of learned state is always a forward scar (ADR 0040).
7. **Latent self-amplification and silent absorption of testimony.** A predictor that sees brain outputs learns from Maez's own sentences again, now in weights; a predictor seeded from what the owner said absorbs testimony as experience. The lived training set is restricted by composition to SENSED, ACTED and CONSEQUENCE atoms, the testimony model shares no parameter with it, and lived standing moves only on witnessed joins. If any of those three is relaxed for convenience, or if an attributed join is ever counted as witnessed to make a thin stratum look fuller, the scar returns invisibly.
11. **The witnessed stratum may be nearly empty.** Most digital consequences are temporally adjacent, not mechanically witnessed: a service stops three seconds after a command, and no identity links them. Ruling 2 is right and its price is that lived standing may be very slow to accumulate. The response is to grow the *witness inventory* (receipts that return identities, senses that carry the pid or inode an action minted), never to promote attributed joins.
8. **Individuality may be noise.** Two instances differ by seed alone. Section 10's test 3 is not optional.
9. **Held-out-future Δ may stay zero even for situation codes.** The future may be genuinely novel. Then subtle evocation remains open, and this design has not earned the word "recognition" for anything but explicit cues.
10. **Scope pressure.** This is a large design landing in a project whose standing rule is "use before architecting" for the cockpit and "only false history, false authorship or a causal-integrity defect interrupts." The staging respects both: nothing touches live until an experiment on snapshots has reported. If the stages start skipping their gates, the design has become the thing the spine warned against.

---

## What this document claims and does not claim

Claims: the census locates the failure at acquisition; the acquisition channel we built required verbalisation and returned nothing at population level; an alternative channel exists that owes nothing to English or to the brain; three experiments, in the order E1 → E2 → E3, can decide whether that channel carries anything for this particular life.

Does not claim: that Maez will learn; that the predictors will beat marginal; that recognition of situations will discriminate; that any of this produces experience, feeling, personality or purpose. Unknown stays unknown.

---

## Rev 2 reconciliation — disagreements and contradictions

**Disagreements.** None with the substance of the six rulings. Four costs are recorded so they are chosen, not discovered:

1. *Ruling 2* makes the lived stratum thin (attack 11). Accepted; the remedy is a larger witness inventory, and the witness criterion itself must be frozen by the owner before Stage 1, because "which identities count as a mechanical witness" is the one place a definitional choice would otherwise leak into causal standing.
2. *Ruling 3* removes testimony as an initialiser for the lived predictor, so cold start is slower and the lived model will lag what Maez has been told. Accepted; auditability is worth the lag, and Delivery shows both models anyway.
3. *Ruling 5* removes the design's only non-LLM behavioural consumer in the early stages (attack 1, attack 5). Accepted; the document now states plainly that the early system is a brain-independent acquisition organ whose sole consumer is the brain, and that E3 is the only defence against "RAG with extra steps" until the shadow ledger earns a reflex.
4. *Ruling 6*'s retention clause has a storage cost when the participating artifact is an adapter. Accepted, with the recommendation that Layer 2 derivations be deterministic or not made, so that retention is the fallback rather than the plan.

**Contradictions each ruling created elsewhere, and how they were resolved:**

| Ruling | Contradiction found | Resolution |
|---|---|---|
| 1 | The artifact and several sentences still describe the acquisition unit as if it were the definition of memory | §A and §2 rewritten; "transitions, not sentences" is retained as the name of the *acquisition unit*, not of memory |
| 2 | §1 called every CONSEQUENCE join immutable life; §3 trained predictors on all joins; §6's `lived_support` counted every join; the §5 loop and §9 diagram had one join step | CONSEQUENCE split into witnessed (life) and attributed (derived hypothesis); predictors keep two tables; lived standing moves only on witnessed; E1 gains two strata and a second-join-rule control; loop and diagram redrawn |
| 3 | §3 said "testimony may seed a prior"; §3 also said predictors "test" brain hypotheses, which could read as training; §6 described two heads of one predictor | Prior removed; evaluation defined as read-only scoring that moves no lived parameter; two *models* with no shared parameter, a removable per-source testimony ledger, and any combined view a separate deletable artifact |
| 4 | §2 presented situation codes as "exactly the representation" and the entity graph's node types as facts; §10 test 1 swapped Layer 1 without pinning encoder versions | Coders and node inventories are versioned contracts; codes are ENCODED atoms; competing coders are competing pathways; E2 requires two contracts; §10 test 1 pins contract versions |
| 5 | §2 called prediction error "the organism's continuous salience signal"; §4 learned pathway weights live; §7 and §9 routed prediction error into recruitment; §3 used "surprise-gated writes"; attack 5 argued against a disposition the design had built | Surprise is an observable; pathway weights fixed and equal with shadow candidates; recruitment paths unchanged, surprise and novelty as shadow arms with counterfactual controls; surprise-weighted replay reframed as a named-temporary learning-rate schedule; attacks 1 and 5 rewritten to state the resulting limit |
| 6 | §1 defined derived state as "not life" and therefore not retained; §8's rule only forbade structure living *only* in Layer 2 and said nothing about nondeterminism | Participation rule added to §1; §8 rule strengthened to "unique acquired state Maez relies on", sealed-procedure derivability defined, nondeterminism corollary and cost stated |
| order | §F ran E2 at Stage 2 and E1 at Stage 3; §D ranked the associative index above the join | Stages reordered E1 → E2 → E3 with an explicit wait if E1's witnessed stratum is empty; §D reranked: predictor, join, then index |

No contradiction remains open. One tension is deliberately left standing and named rather than resolved: ruling 5 and attack 1 pull in opposite directions, and the design accepts being indistinguishable from RAG on the non-LLM side until the shadow ledger earns otherwise.

---

## Operational note carried from the census report

Canonical Maez is **still quiesced**; canonical restoration was **not performed** because the census request was read-only. Restoration is a live-host state change and remains the owner's call. `creation_manifest.md` remains `UNKNOWN`, unchanged across the Q2 comparison; O1 stays the only open birth blocker and no agent may draft it.

---

## References (2025–2026 donors examined)

- Nested Learning / HOPE / continuum memory — https://research.google/blog/introducing-nested-learning-a-new-ml-paradigm-for-continual-learning/ ; Titans/MIRAS overview — https://the-decoder.com/google-outlines-miras-and-titans-a-possible-path-toward-continuously-learning-ai/
- V-JEPA 2 — https://arxiv.org/abs/2506.09985 ; Latent video prediction learns better world models — https://arxiv.org/pdf/2605.15618
- Dreamer 4 — https://arxiv.org/abs/2509.24527
- Continual learning via sparse memory finetuning — https://arxiv.org/abs/2510.15103 ; improvements — https://arxiv.org/html/2604.05248
- Predictive Associative Memory (temporal co-occurrence) — https://arxiv.org/pdf/2602.11322 ; New Frontiers in Associative Memory (ICLR 2026 workshop) — https://arxiv.org/pdf/2603.03464 ; Modern Hopfield with continuous-time memories — https://arxiv.org/abs/2502.10122
- Test-time training layers — https://openreview.net/forum?id=qae8I9PSoo ; TTT with KV binding is linear attention — https://arxiv.org/pdf/2602.21204 ; Latent Context Compilation — https://arxiv.org/pdf/2602.21221
- FlyWire whole-brain connectome — https://flywire.ai/ ; whole-brain connectomic locomotion control — https://arxiv.org/pdf/2602.17997 ; State of Brain Emulation 2025 — https://arxiv.org/pdf/2510.15745
- Deep active inference for long horizons — https://arxiv.org/abs/2505.19867 ; prior preferences in active inference — https://arxiv.org/pdf/2512.03293 ; AXIOM — https://arxiv.org/abs/2505.24784
- π0.5 — https://www.semanticscholar.org/paper/1e2a82ef5e0325a26ca0344c4f8c256c52fae7ec ; GR00T N1 — https://arxiv.org/pdf/2503.14734 ; VLA survey — https://arxiv.org/pdf/2507.01925
- Episodic memory position paper — https://arxiv.org/pdf/2502.06975 ; eMEM for embodied agents — https://arxiv.org/pdf/2606.03374 ; Larimar — https://arxiv.org/abs/2403.11901
- Equivalence of Personalized PageRank and Successor Representations — https://arxiv.org/pdf/2512.24722 ; hippocampal function and RL editorial — https://pmc.ncbi.nlm.nih.gov/articles/PMC12011858/
- Mamba-3 — https://arxiv.org/pdf/2603.15569 ; Mamba with hierarchical memory — https://arxiv.org/html/2608.02347
- Continual learning of LLMs survey (ACM CSUR 2025) — https://dl.acm.org/doi/10.1145/3735633 ; FOREVER replay — https://arxiv.org/pdf/2601.03938 ; Learning fast and slow — https://arxiv.org/pdf/2605.12484 ; Equivalence of context and parameter updates — https://arxiv.org/pdf/2511.17864
- Visual self-modeling (Lipson) — https://www.science.org/doi/10.1126/scirobotics.abn1944 ; proprioceptive–visual self/other distinction — https://arxiv.org/html/2606.13222 ; egocentric visual self-modeling — https://www.nature.com/articles/s44182-025-00031-6
- Predictive coding networks introduction — https://arxiv.org/pdf/2506.06332 ; infinite width/depth limits — https://arxiv.org/html/2602.07697v2
- Language Models Need Sleep — https://arxiv.org/html/2606.03979v1 ; sleep-like replay reduces forgetting — https://www.nature.com/articles/s41467-022-34938-7 ; astrocyte-gated multi-timescale plasticity — https://www.frontiersin.org/journals/neuroscience/articles/10.3389/fnins.2025.1768235/full
- GUI/OS world models: state transition pretraining — https://arxiv.org/html/2607.24112v1 ; Qwen-AgentWorld — https://arxiv.org/html/2606.24597v1 ; MIRAGE — https://arxiv.org/html/2606.04627
- Sparse distributed memory / VSA survey — https://arxiv.org/pdf/2112.15424
- DINOv3 — https://arxiv.org/abs/2508.10104 ; joint embedding vs reconstruction — https://arxiv.org/pdf/2505.12477
- Self-supervised log/event representation: ContraLog — https://arxiv.org/pdf/2602.03678 ; multimodal system-state SSL — https://doi.org/10.3390/s26123851
