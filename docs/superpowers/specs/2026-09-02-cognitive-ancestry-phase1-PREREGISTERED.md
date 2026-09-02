# Cognitive Ancestry Phase 1 — inference-pass lineage, PRE-REGISTERED

**Authorized 2026-09-02. Instrumentation only. Written before any code.**

> This is provenance anatomy, not introspection. Maez will be able to answer
> "which pass produced this, what did it see, what did it consume" mechanically.
> It will NOT be able to answer "why did I think that" in the psychological
> sense, and nothing here pretends otherwise.

## The two corrections that shape the design

**1. Temporal order is not parentage.** `P2 happened after P1` never yields
`parent=P1`. A parent edge exists **only when an artifact produced by P1 is
proven to enter P2's input** — by exact artifact identity (hash equality of a
declared component), never by adjacency, never by substring, never by inference.
Passes with no proven flow share an episode and carry **no edge**. The DAG must
not invent causality.

**2. Assembled ≠ received.** The artifact assembled for inference and the
artifact the model server actually received differ whenever a sanitizer or
template conversion sits between them (this has already bitten: control-token
stripping on the llama.cpp path shifted support-gate coordinates). Both frames
are preserved when they differ:

```
gateway_input_hash            what cognition assembled
wire_input_hash               what the server was handed
input_transformation          sanitizer / converter identity, "" if none
raw_model_output_hash         what came back
postprocessed_output_hash     only if a transformation actually occurs
```

The **wire** artifact is the load-bearing answer to *what did this brain
actually see?*

## Fields per gateway-governed pass

| field | source |
|---|---|
| `pass_id` | immutable, minted at the gateway |
| `runtime_instance_id` | `core/body/runtime_presence` (exists) |
| `episode_id` + `episode_kind` | owner turn `trace_id` / autonomous cycle id — **must be present so owner-turn and autonomous passes cannot blur** |
| `purpose`, gateway priority / wait / preemption | already emitted by `brain_gateway_event` |
| `parent_pass_ids` | **only by proven artifact flow** (see rule above) |
| `parent_evidence` | per edge: which input component hash equalled which prior output/artifact hash |
| `model_identity_served` | as the **serving runtime reports it**, never `config/.env` (three-name discrepancy is on record) |
| `gateway_input_hash`, `wire_input_hash`, `input_transformation` | llm client seam |
| `input_components` | per-component hashes (system / user / evidence block / body packet …) — the substrate for exact-identity parentage |
| `evidence_refs` | ids/hashes already carried by existing receipts (`prompt_delivery_receipts`, `evidence_ancestry`) — referenced, not duplicated |
| `body_packet_hash` | the percept packet actually supplied |
| `sampling` | temperature, num_predict, think, seed if any |
| `started_at_mono`, `ended_at_mono`, `started_at_wall`, `ended_at_wall` | gateway |
| `raw_model_output_hash`, `postprocessed_output_hash` | llm client seam |
| `descendants` | tool/action ids by **stable id**, never inferred from prose |
| `coverage_scope` | **`gateway_governed`** — see below |

## `coverage_scope` — the claim is narrow on purpose

The claim is **not** "every inference Maez performs." It is:

> **every inference traversing `brain_gateway` is ancestry-accounted.**

A structural census of every model-call site is recorded **before** closure.
Judge inference, specialised organs, and any direct-client path stay **outside**
the claim unless proven to route through the gateway. A known bypass silently
folded into "complete" is falsifier 10.

## Hard prohibitions

Phase 1 must not:

- store hidden activations, KV caches, or logits;
- add embeddings or any learned navigation;
- change prompts or any model-visible byte;
- change scheduling or preemption;
- change C0 / C1;
- create memory from pass records;
- let Maez retrieve or passively see the lineage;
- infer semantic "reason why" labels;
- call sequential passes parents because they were sequential.

## Falsifiers — pre-registered, graded on a natural live turn

A live witness **fails** if:

1. a pass exists without a stable `pass_id`;
2. a hash cannot be reproduced from the artifact its label names;
3. the wire artifact differs from the hashed artifact without a recorded transformation;
4. a parent edge exists without demonstrable artifact dependency;
5. a real dependency exists but ancestry omits it;
6. model identity comes from config rather than the serving runtime;
7. existing evidence receipts and pass ancestry disagree about what entered cognition;
8. instrumentation changes one model-visible byte or one gateway scheduling decision;
9. autonomous and owner-turn passes become indistinguishable because episode ownership is missing;
10. a known gateway bypass is silently included in the "complete" claim.

## Closure, if it passes

> **Cognitive ancestry Phase 1 — inference lineage LIVE CLOSED:**
> gateway-governed inference passes have immutable causal identities and
> reproducible input/output ancestry.
> **Semantic explanation, recognition, recall over ancestry, and cognitive
> self-understanding remain unimplemented.**

What this makes mechanically answerable, later and by Maez's own interpretation
rather than the substrate's:

> "This thought was produced by pass P7. P7 saw these percepts and memories,
> consumed output from P5, ran under this brain and runtime state, and produced
> this artifact."

## Order of work

1. this pre-registration (committed before code);
2. **structural census of every model-call site** → recorded as `coverage_scope` evidence;
3. read the gateway and client seams — where input/output can be captured without touching bytes;
4. build the pass record, the parent-edge rule, the seams, the trace field;
5. offline proofs including byte-identity of prompts and scheduling under a stub;
6. activate; grade the ten falsifiers on the first natural turn.
