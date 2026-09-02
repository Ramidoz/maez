# Cognitive Ancestry Phase 1 — inference lineage LIVE CLOSED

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

---

# Coverage census — recorded before the claim, as required by `coverage_scope`

Structural census of every model-call site in `core/`, `daemon/`, `skills/`
(tests excluded), classified by the entry point actually used.

| entry point | sites | traverses `brain_gateway`? | ancestry-accounted? |
|---|---|---|---|
| `llm_client.chat(...)` non-stream | **37** | **yes** — `chat()` → `GATEWAY.submit` | **yes** |
| `llm_client.chat(..., stream=True)` | **0 callers** | no — returns the backend stream directly | no (no callers today) |
| `llm_client.chat_direct(...)` | **1** — `core/routing/routing_comprehension.py:179` | no — "Direct non-gateway chat for tiny deterministic classifier calls" → `_chat_primary_openai` | **no** |
| `core/cognition/grounding_judge.py` | direct `urllib` → `JUDGE_BASE_URL/v1/chat/completions` (port 8081) | no | **no** |
| `core/cognition/support_verifier.HttpSupportVerifier` | direct → `http://127.0.0.1:8083` (MiniCheck) | no | **no** |
| `core/routing/fast_backend_local.py` | direct `requests.post(OLLAMA_URL)` | no | **no** |

Purpose scopes in use on the gateway path (20 `with_purpose` sites): `owner_reply`,
`owner_recall`, `voice_reply`, `daemon_cycle_generation`, `daemon_cycle_rewrite`,
`daemon_cycle_retry`. The remaining gateway sites run under the default
`neutral` purpose — still governed, still accounted, recorded as `purpose=neutral`.

**The claim is therefore exactly:** every inference traversing `brain_gateway` is
ancestry-accounted. The five rows marked **no** are outside it and stay outside
until proven routed through the gateway. Folding any of them in silently is
falsifier 10.

## Facts the seam reads established (design inputs, not claims)

- Contextvars propagate along the chat path: the only thread hop between a
  caller and `llm_client.chat` is the cancel-closer thread, and every executor
  dispatch on the owner-turn path uses `copy_current_context_callable`. Episode
  identity therefore rides a contextvar.
- The owner turn's true boundary is `daemon/inbound_core.run_inbound_turn`
  (v2 live: `MAEZ_INBOUND_CORE_V2=1`), keyed on the surface's `event_identity`
  (`update:<id>` / `message:<id>`). `handle_message` mints the trace later and
  opens an episode only if none exists (the non-v2 `maez_adapter` path).
- Autonomous work runs on `_reasoning_loop_thread`; `_mark_cycle_stage` is the
  single seam every stage passes through, so each `(instance, cycle, stage)` is
  its own episode. `cycle_count` alone is not stable across daemon restarts.
- Two real transformations sit between assembly and the server on the llama.cpp
  path: `_sanitize_messages_for_llamacpp` (input, strips control tokens) and
  `_strip_special_tokens` on every output chunk. The parser previously
  discarded the chunk's `model` field; it is now retained as `model_served`.
- Only owner turns produce a `Trace`; the canonical pass sink is therefore
  `logs/inference_passes.jsonl` for every pass, with owner-turn passes
  additionally attached to the trace.
- `execution_fingerprint(action, params)` is already computed for every executed
  action (the dedup key from `30a8034`); it becomes `ToolCall.call_id`, and
  `produced_by_pass_id` is taken from the response object whose text was
  parsed — artifact flow, not timing.

---

# Built, activated, awaiting the natural live witness

| | |
|---|---|
| organ | `1f74395` |
| fix | `7f4f81c` — top-level `hashlib` import in `llm_client.py` |
| live since | 2026-09-01 21:18:44 CDT, pid 60549, `MAEZ_COGNITIVE_ANCESTRY_ENABLED=1` |
| offline proof | 18 tests: the ten falsifiers where offline-checkable, canonical-row == trace-copy, gate-off records nothing, byte/purpose identity flag on vs off, and an SSE replay through the **real** parser/stream/`chat()` |
| reversion | an adjacency-as-parentage mutant fails exactly the two parentage tests, then restores clean |
| regressions | three failures in the combined run reproduced at HEAD with this work stashed — pre-existing (`test_inbound_core_equivalence` order dependency; `FakeMemory` lacking `format_for_prompt_with_receipt` from `eb986a4`) |

## An incident worth keeping: a stub above the seam is not a witness of the seam

The first version of the byte-identity test (F8) stubbed `start_cancellable_chat`
— *above* the real socket stream. It passed. The real path had a `NameError`
waiting in `_start_llamacpp_stream` (`hashlib` used, never imported at module
level; an earlier guard had matched an *indented* local import). With the flag on,
the first live gateway call would have raised inside the stream builder —
**outside** the ancestry try/except — and failed Maez's reply.

Caught only when a second test replayed a canned llama.cpp SSE response through
the **real** parser, stream and `chat()` with a fake socket. That test now also
proves what the stub could not: served model retained from the server's chunks,
raw output kept pre-strip while the caller still receives stripped text, wire
hash == the exact body sent, the sanitizer named as the input transformation.

> **Test the seam you wired, not a stand-in above it.** If the assertion would
> pass with the real component deleted, it is not witnessing that component.

## Two runtime boundaries occurred — NOT graded as the runtime-presence witness

Both restarts were mine, for engineering reasons (activation; the hashlib fix).
The organ read both correctly and they are preserved as evidence, but they are
**self-inflicted**, so grading them against the pre-registered runtime-presence
checks is the owner's call, not mine.

```
9b525234db8a  ->  be23487df310   21:16   break_shutdown_known   offline ~0.98 s exact
be23487df310  ->  104cfd4a0450   21:18   break_shutdown_known   offline ~0.95 s exact
```

Current instance `104cfd4a0450`. Runtime watcher re-baselined to it. Capture from
the first boundary preserved at
`/var/tmp/runtime-witness/state.activation-boundary-21-16.json`.

## Watchers armed (all read-only)

- `ancestry-witness` — first natural owner-turn trace carrying `inference_passes`
- `ancestry-autonomous` — first gateway-governed pass recorded live, any episode
- `runtime-witness` — next boundary from `104cfd4a0450`
- `authorship-witness2` — support-gate Attempt 2 (unchanged)

No brain call had traversed the gateway since the fix restart at the time of
writing (doorman idle-skipping), so **zero pass rows is consistent with zero
calls, not with a broken recorder** — the replay test is the evidence for the
recorder; the live row is the evidence still owed.

## First live passes — 2026-09-01 21:19 CDT, autonomous (not the pre-registered witness)

Two gateway-governed passes recorded within a minute of the fix restart, both
`episode_kind=autonomous_cycle`, purpose `daemon_cycle_generation`:

```
ip_9816f32ca1204ad0   cycle:104cfd4a0450:1:reasoning_model   27 chars out    1,940 ms
ip_751aad53cc4d448f   cycle:104cfd4a0450:2:reasoning_model   364 chars out   3,215 ms
```

What a single live row can settle, both rows: stable `pass_id` (F1); every
named hash present and 64-hex (F2, well-formedness — reproducibility needs the
artifact, which the sink does not retain by design); frames named — input
`openai_chat_payload` with gateway == sanitized (nothing to strip), output raw ==
postprocessed with `output_transformation=""` (F3); **`model_served=qwen38-27b`
from the server's chunks, `model_requested=qwen36-35b-sft` from config, and they
differ** — the three-name discrepancy is now carried per pass from the serving
runtime's own word (F6); episode id and kind present, keyed on the live instance
(F9); `coverage_scope=gateway_governed` (F10); `runtime_instance_id` == the live
instance; **2 `brain_gateway_event` lines ↔ 2 `inference_pass` lines in the same
window** (receipts agree). `parent_pass_ids=[]` on both — correct, the two cycle
passes share no artifact.

This is the recorder's live evidence. It is **not** the pre-registered witness:
that requires a natural **owner-turn** trace carrying `inference_passes`, on
which all ten falsifiers are graded together. Watcher armed.


---

# Live witness — 2026-09-02 02:24:33 UTC, trace `3262cadc029d5606c56e69d9` — ALL TEN HOLD

A natural owner turn (13-char message, `replied`, 0 tool calls). Two passes in
one owner episode: planner `owner_reply` (4 chars out) then synthesis
`owner_recall` (294 chars out), both `model_served=qwen38-27b` ≠
`model_requested=qwen36-35b-sft`, both `coverage_scope=gateway_governed`.

| # | falsifier | verdict | evidence |
|---|---|---|---|
| 1 | pass without stable id | **holds** | both `ip_…`, 19 chars, immutable |
| 2 | hash not reproducible from its artifact | **holds** | all five named hashes 64-hex; and see F7 — an independent receipt reproduces the system-component hash |
| 3 | wire ≠ hashed without a recorded transformation | **holds** | gateway == sanitized (`openai_chat_payload`); raw == postprocessed (`""`) — no divergence, no claim |
| 4 | parent edge without artifact dependency | **holds** | no edges; the planner's 4-char output never entered synthesis input, so none was invented |
| 5 | real dependency omitted | **holds — vacuously** | 0 tool calls this turn; descendants-by-artifact-flow was **not exercised live** (proven offline) |
| 6 | model identity from config | **holds** | served from the server's chunks, differs from the config label on both passes |
| 7 | receipts and ancestry disagree | **holds — strongly** | focused renderer's `prompt_delivery_receipt.prompt_sha256` **==** the synthesis pass's `msg0:system` component sha256; trace copy == canonical rows |
| 8 | one model-visible byte or scheduling decision changed | **holds — offline** | stub + real-seam SSE replay: same purpose, same reply, messages untouched, flag on vs off; no scheduling anomaly on the live turn |
| 9 | owner and autonomous passes indistinguishable | **holds** | both `episode_kind=owner_turn`, one episode id, disjoint from every autonomous episode in the sink |
| 10 | known bypass silently counted | **holds** | scope declared on every pass; bypasses enumerated in `KNOWN_BYPASSES` and the census |

## Closure

> **Cognitive ancestry Phase 1 — inference lineage LIVE CLOSED:**
> gateway-governed inference passes have immutable causal identities and
> reproducible input/output ancestry.
> **Semantic explanation, recognition, recall over ancestry, and cognitive
> self-understanding remain unimplemented.**

Two limits stated so the closure cannot be read as more than it earned: F5 was
satisfied vacuously (no tool call on the witness turn — the descendant link is
proven offline only), and F8's live half is absence of anomaly, its proof being
the offline byte-identity tests. Neither widens or narrows the claim above.

Evidence frozen at
`docs/superpowers/witness/evidence/cognitive-ancestry-phase1-witness-2026-09-02/`
— hashes and ids only, no user text.
