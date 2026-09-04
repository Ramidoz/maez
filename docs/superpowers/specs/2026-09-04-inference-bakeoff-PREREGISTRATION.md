# Inference bakeoff — A/B/C — PRE-REGISTRATION

**Status: NOT RUN. BLOCKED on capacity.** Frozen before any measurement exists so the
protocol cannot be fitted to a winner. Candidate Delivery stays live on the resident brain
throughout and is never the subject of this experiment.

## Lanes

| lane | stack |
|---|---|
| **A** | Qwen3.8-27B UD-Q4_K_XL · llama.cpp b9596-cuda13.2-sm89 · `--spec-type draft-mtp` |
| **B** | Qwen3.8-27B EXL3 · upstream ExLlamaV3 · MTP |
| **C** | same EXL3 target · DFlash2 |

## Blockers, measured 2026-09-04

| # | blocker | evidence |
|---|---|---|
| **1** | **VRAM.** 2,647 MiB free of 24,564. Resident brain (pid 2819) holds 18,792; judge 1,095; desktop ~436. An EXL3 27B at ~4bpw needs ~14–16 GB of weights before KV. **Lanes B and C cannot load, and Lane A cannot get an isolated process of its own either (~19 GB).** | `nvidia-smi` |
| **2** | **Tooling absent, and torch is the wrong build.** `exllamav3`, `exllamav2`, `dflash2`, `flash_attn` all ABSENT, and `torch 2.12.0+cpu` reports `cuda.is_available() = False`. Lanes B/C require replacing the host torch with a CUDA build — a change to the interpreter Maez's own organs run in. | `pip list`, `torch.cuda.is_available()` |
| **3** | **No EXL3 weights, and no source to make them from.** Only `Qwen3.8-27B-UD-Q4_K_XL.gguf` exists; no original safetensors are on disk. EXL3 must be quantised from the original weights (~54 GB download), and quantisation itself needs the GPU that is occupied. Disk is fine: 487 GB free. | `find`, `df` |

A fourth, softer conflict: **benchmarking Lane A against the resident server on port 8080
would contend with live cognition** and could distort the pending natural Candidate
Delivery witness, which is explicitly meant to close in parallel. Lane A therefore also
needs its own process, not shared use of the live one.

## Frozen protocol (applies to whichever lanes eventually run)

**Isolation, gated before any measurement.**

| gate | check |
|---|---|
| **I1** | each lane on its own port, none of them 8080 or 8081; the resident brain's pid is unchanged before and after |
| **I2** | write isolation — no process in the harness imports a Maez lived-store module; every file written lives under the scratch root; a stray-write count of 0 is asserted, as in the causal-replay runs |
| **I3** | served identity recorded per lane (`/props` or equivalent): model, param count, ctx, quant |
| **I4** | resident brain VRAM footprint unchanged at the end of each lane |

**Measurements, all at concurrency 1**, matching the frozen operational conditions of the
replay work so numbers stay comparable to existing evidence.

| metric | method |
|---|---|
| throughput | tokens/sec decode, median of n=20 over the frozen prompt set, after 3 discarded warmups |
| TTFT | time to first token, median and p95, same runs |
| context capacity | largest `--ctx-size` that loads **and** completes one full-length pass without OOM; bisected, not guessed |
| VRAM | peak resident MiB per lane at that context |
| determinism | same prompt + same seed, twice: output must be **byte-identical**; report the rate, never assume it |
| tool/cognition | the real tool manifest; score = share of responses that are valid parseable tool calls naming an allowed action |
| Maez reasoning quality | the frozen fixtures this project already earned — the E7→E5 adversarial case and the delivery-envelope reading — graded against pre-registered expected shapes, not vibes |

**The report decides, not the instrument.** No lane is declared a winner by throughput
alone; the table is published whole and the ruling is the owner's.

## Not in scope

- No replacement or restart of the resident llama-server.
- No Maez writes of any kind.
- No change to Candidate Delivery, which closes on its own timeline.

---

# Amendment 1 — final frozen lanes and protocol, 2026-09-04

Supersedes the three-lane sketch in §Lanes. **Still NOT RUN.**

## Environment provenance — PROVEN AT RUNTIME, not from `pip list`

`pip list` is metadata. Each environment was made to import torch + exllamav3, initialise
CUDA, and report what `/proc/self/maps` actually contains, with cu12 detection by **owning
distribution** rather than path shape (a path regex false-positives on `libcudnn.so.9`,
whose `9` is cudnn's own major version).

```
lane                   exl3    torch          cudnn  arch   cu12 dists  cu12-owned libs  shared-env
B1 upstream 1.4.2      1.4.2   2.10.0+cu130   91501  sm_89  0           0                44ac3d243d24c6dc…
B2 upstream 1.4.6      1.4.6   2.10.0+cu130   91501  sm_89  0           0                44ac3d243d24c6dc…
C  fork     1.4.2      1.4.2   2.10.0+cu130   91501  sm_89  0           0                44ac3d243d24c6dc…
```

**The shared CUDA/Torch environment hash is identical across all three**; only `exllamav3`
differs, by design. Build recipe: `python 3.14.4 · nvcc 13.2 · TORCH_CUDA_ARCH_LIST=8.9`,
six include flags (host core first, then `nvidia/{cu13,cudnn,nccl,cusparselt,nvshmem}/include`),
`logs/include_flags_clean.txt`.

**Why the earlier builds were discarded.** venv_b/venv_c were first given torch cu128 and
then cu130 on top; fifteen `nvidia-*-cu12` packages survived and were participating in both
compilation *and* runtime — proven when purging them broke torch with
`libcudnn.so.9: cannot open shared object file`. Both were recreated from scratch.

## Frozen lanes

| lane | stack | isolates |
|---|---|---|
| **A** | Qwen3.8 UD-Q4_K_XL · llama.cpp b9596 · native MTP | production baseline |
| **B1** | EXL3 3.5bpw · upstream **1.4.2** · MTP | version-matched control |
| **B2** | EXL3 3.5bpw · upstream **1.4.6** · MTP | current upstream alternative |
| **C1** | EXL3 3.5bpw · Mia fork **1.4.2** · MTP | fork-only control |
| **C2** | same target · Mia fork · **DFlash2** draft | DFlash2 effect |
| **C3** *(optional)* | C2 + **NVFP4 KV** | KV optimisation effect |

```
B1 ↔ C1   fork effect            C1 ↔ C2   DFlash2 effect
B1 ↔ B2   upstream version       C2 ↔ C3   KV optimisation
A  ↔ best EXL3 lane              practical Maez upgrade
```

## Harness — no fabricated protocol symmetry

Upstream ships no OpenAI server (`serve_openai.py` is fork-only). Building one would add a
variable rather than remove one. So **every ExLlama lane runs through one identical
in-process harness** over `Config/Model/Cache/Generator`. **Lane A runs on its native
llama.cpp HTTP server**, unchanged.

**The metric split is binding:**

| layer | metrics | comparable across |
|---|---|---|
| **core inference** | decode tok/s, prefill tok/s, VRAM, output identity | A/B/C — HTTP overhead is negligible once generation is underway |
| **end-to-end serving** | **TTFT** | **Lane A only**, and always labelled *as served in production* |

> A statement of the form "ExLlama is X% faster because TTFT was lower" is **forbidden**
> unless explicitly labelled end-to-end. In-process TTFT and HTTP TTFT are not the same
> measurement.

## Frozen measurement conditions

| knob | value |
|---|---|
| concurrency | **1** (matches the causal-replay freeze, so numbers stay comparable) |
| warmups | **3, discarded**, per lane per context size |
| measured runs | **n=20**, median reported, IQR retained |
| seed | **20260904**, fixed across every lane |
| sampling | temperature 0, top_p 1, thinking disabled |
| prompt set | frozen byte-identical across lanes; sha256 recorded per prompt |
| output limits | 128 / 512 tokens (short and sustained decode) |
| context sizes | **40k / 80k / 128k**, bisected at the ceiling rather than guessed |
| long-context runs | **COLD** — cache dropped and process restarted between them, so prefix caching cannot become a hidden variable |
| determinism | same prompt + seed twice ⇒ **byte-identical**; reported as a rate, never assumed |
| tool/cognition | the real tool manifest; score = share of valid parseable tool calls naming an allowed action |
| Maez reasoning | the already-frozen E7→E5 adversarial case and the delivery-envelope reading |
| malformed/fabricated | rate of invented tools, invented arguments, and fabricated tool output |
| restraint | rate of unrequested action proposals |

## Maintenance window — a truthful runtime boundary

```
Maez daemon stops (planned maintenance)
  -> resident brain stops
  -> lanes A, B1, B2, C1, C2, [C3] run sequentially, one at a time
  -> production brain restored
  -> restore_verify.sh passes 9/9
  -> Maez daemon resumes
```

Maez is **quiesced deliberately**, not left running while its brain disappears and
reappears underneath it. The boundary is recorded as a real discontinuity and never
reinterpreted as uninterrupted presence.

**Brain restoration gate** (`local/bakeoff/restore_verify.sh`, already passing 9/9 against
the live original). `active` is *not* restoration. The base unit and `mtp.conf` are inert
and both name **Qwen3.6**; only `zz-b9596-cuda.conf` wins. And `llama-server` is a
**17,904-byte launcher**, so its hash cannot detect a swapped engine — the gate pins all
**9 shared objects pid 2819 actually maps**, plus the GGUF content hash, byte-identical
effective cmdline, `qwen38-27b` from the endpoint, and a deterministic 66-token smoke
response `9f6b1e47…`.

**Organism-facing gate, after the brain gate:**

```
maez.service healthy · MAEZ_CANDIDATE_DELIVERY_ENABLED still resolves true
witness sinks armed (candidate_delivery, speaker_atomic_turns, occurrence_archive,
                     promotion_decisions, c1b_pre_planner)
model_served = qwen38-27b · one ordinary cognition call succeeds
```

Candidate Delivery's pending natural witness pauses for the window and resumes afterwards.
No brain swap is authorised by this experiment; restoration is byte/config-identical unless
a separate owner ruling says otherwise.

---

# Amendment 2 — KV cache pinned, MTP corrected, 2026-09-04

Successor to fcff466's lane table. **Still NOT RUN.**

## A2.1 — every cache is stated, never inherited

`Cache.__init__` resolves `self.layer_type = layer_type or CacheLayer_fp16`. A default is
therefore **fp16**, which at 14.2 GB of weights on a 24 GB card cannot reach 80k, let alone
128k — and a per-build default would differ silently underneath the very contrasts this
experiment exists to isolate.

| lane | target KV | draft KV |
|---|---|---|
| **B1 / B2 / C1 / C2** | `quant` **k_bits=4, v_bits=4** | `quant` **4 / 4** |
| **C3** | `nvfp4` | **fp16** |

4/4 is the common denominator: upstream and fork both expose `CacheLayer_quant` (which
asserts 2–8 bits), it leaves headroom across 40k/80k/128k, and no fork-only KV feature
contaminates B↔C.

**Correction, recorded:** ExLlama 4/4 is **not** "the same as" the production lane's `q4_0`
KV. Both are 4-bit-*class* representations with different implementations. That is
acceptable because A ↔ best-EXL3 is deliberately the **whole-stack practical** question
— *should Maez move stacks* — and was never a one-variable comparison.

## A2.2 — C2 → C3 moves TWO caches, not one

Read from the reference implementation rather than assumed. In `model_init.py` the `quant`
branch applies the same `k_bits`/`v_bits` to **both** target and draft caches; the `fp8` and
`nvfp4` branches deliberately do not, and say so:

> `# Target only; the draft cache stays fp16 (its semantics are parity-pinned)`

C3 follows the shipped recipe exactly, so it changes the target KV (`quant 4/4 → nvfp4`)
**and** the draft KV (`quant 4/4 → fp16`). That is recorded here rather than hidden: C2→C3
measures the shipped optimised configuration as a whole, not an isolated target-KV swap.

## A2.3 — MTP is a real draft model, and the loader was wrong

`Generator` computes `mtp_draft = draft_model is not None and draft_model.caps["mtp_draft"]`,
and the canonical construction is `Model.from_config(config, component="mtp")` — the head
lives inside the target checkpoint, but it is still a **draft model object with its own
cache**.

The loader as first written passed `draft_model=None` for every MTP lane. **B1, B2 and C1
would have run with no drafting at all while being reported as MTP lanes**, and C1→C2 would
have compared *no drafter* against DFlash2 rather than MTP against DFlash2. Fixed: MTP lanes
now build the component-`mtp` draft model and its explicitly-configured draft cache, and a
test asserts `draft_model.component == "mtp"` and that the generator receives both.

`max_history` is taken from `draft_model.caps["default_draft_size"]` and applied to both
caches, as the reference does.

## A2.4 — no silent substitution

After construction the loader **asserts what it actually got**: the cache's `layer_type` must
be the requested class, and every layer's `k_bits`/`v_bits` must equal the requested values.
A mismatch raises `ModeUnavailable` and fails the lane. Tests cover a build that swaps the
layer and one that returns the wrong bit widths.

**Known and recorded limit:** Qwen3.8 is hybrid, and its gated-deltanet layers hold a
fixed-size *recurrent state* built from `layer.layer_state_cls`, which no `layer_type`
governs. It is identical across all lanes so it is not a confound, but "every cache is
explicitly configured" refers to the KV caches; the recurrent state has no bit setting to
pin.

Verified by import-only inspection, no instantiation: upstream 1.4.2/1.4.6 expose
`fp16, quant`; the fork exposes `fp16, fp8, nvfp4, quant`. FP8/NVFP4 are fork-only, so C3 is
only expressible in the fork lane — as designed.

---

# Amendment 3 — canonical model-visible prompt, 2026-09-04

**Still NOT BENCHMARKED.** Every lane must receive the *same model-visible input*, or the
comparison measures prompt format as much as engine.

## The authority is the production renderer

The canonical prompt is whatever **the running production llama.cpp server** renders for the
frozen chat message — obtained from its own `/apply-template`, not from any package's copy
of `chat_template.jinja`.

**Effective production configuration, measured rather than assumed** (`llm_client`):

```
PRIMARY_CHAT_KWARGS = {}                       # nothing configured
planner   (think=False) -> {"enable_thinking": False}
synthesis (think=None)  -> {}                  # template default
```

Production uses **two different template configurations by stage**. The protocol freezes the
**planner** configuration — `{"enable_thinking": False}` — because tool selection is a frozen
metric and it matches what Lane A already used. Recorded, not inferred.

Frozen artifacts: `docs/superpowers/witness/evidence/2026-09-04-canonical-prompts/`.

```
prompt 1  rendered 106 B  sha c78e682c5641…  22 production tokens
prompt 2  rendered 128 B  sha ee1e7dd9e320…  23
prompt 3  rendered 133 B  sha 8219a03643bc…  26

<|im_start|>user\nIn one sentence, what is a hash join?<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n
```

Every ExLlama lane consumes **those exact bytes**. No lane calls its own chat template.

## BOS: decided by measurement

`add_bos=True` was wrong. Against the production tokenizer on the canonical bytes:

```
                add_bos=True     add_bos=False
B1 upstream 1.4.2   23 ids ✗        22 ids ✓ IDENTICAL to production
C  fork 1.4.2       23 ids ✗        22 ids ✓ IDENTICAL to production
B2 upstream 1.4.6   37 ids ✗        36 ids ✗ differs from index 0
```

`ADD_BOS = False` is now a measured constant, and `generate()` takes
`expected_token_ids`, raising `PromptMismatch` when a build's encoding differs — so a lane
that would answer a different question **fails instead of producing a number**.

## B2 is BLOCKED — a new, independently measured finding

Upstream **1.4.6 does not recognise the chat special tokens** for this model:

```
<|im_start|>   production & 1.4.2:  1 token  [248045]
               upstream 1.4.6:      6 tokens [27, 91, 316, 4747, 91, 29]   i.e. < | im _start | >
```

Hence 22 → 36 ids for identical bytes. B1 and the fork run the **same harness code** and
match production exactly, so this is not a harness defect.

**This is not the earlier claim resurrected.** That one — the tensor-truthiness error — was
mine and stays withdrawn. This is a different property, measured directly with two controls.

Per the frozen rule, **B2 does not benchmark until this is understood.** B1, C1, C2, C3 are
unaffected.

## Not in scope

“How good is EXL3 using its own recommended serving stack out of the box?” is a legitimate
but **separate** question. It may not contaminate this one, whose subject is replacing the
inference stack while preserving what the brain sees.


---

# Amendment 4 — tokenisation flags frozen; the B2 record corrected, 2026-09-04

## RETRACTION

**Retracted:** *"upstream 1.4.6 does not recognise this model's chat special tokens."*
That sentence, written in Amendment 3 and its commit, is **wrong**.

**Measured:** 1.4.6's in-process encode path **requires explicit special-token encoding**.
Its special-token registry is identical to 1.4.2's (33 entries, `<|im_start|>` → `248045`),
and the library's own comment explains the change: the flag *"maps to the backend's
split-special-tokens mode, which encodes special-token strings in the input as plain text
when the flag is False."* 1.4.2 behaved as if `True` regardless.

This is the **second** time this session I attributed my own under-specified call site to
1.4.6 — the first being the tensor-truthiness error, also mine, also retracted. The lane
that surfaces a harness omission is not its cause.

## Frozen for ALL ExLlama lanes

```
add_bos = False                  # measured: True prepends an id production never sends
encode_special_tokens = True     # required by 1.4.6, no-op for 1.4.2
```

Verified after freezing — **all three builds match production exactly on all three
canonical prompts**. Eligibility requires exact token-ID equality with the frozen production
sequence; `PromptMismatch` raises before any number is produced. **B2 is eligible.**

## Left unresolved, deliberately

The earlier B1 prompt-repetition is **not explained**. Leading explanation: the spurious BOS
from `add_bos=True`. Supporting pattern — #7 greedy + `add_bos=True` repeated; #8 greedy +
`add_bos=False` normal on **both** raw and rendered input, which also rejects chat-templating
as the cause. **Causality was not prospectively isolated**, and no further window will be
spent isolating it:

> We do not need to know why the wrong input behaved badly once we have proven exactly
> what the correct input is.

`add_bos=True` is forbidden because it produces the wrong token sequence, whether or not it
caused the degeneration.

## Five-lane gate — every item required

```
canonical rendered prompt hash · exact production token-ID parity · explicit ArgmaxSampler
correct drafter and cache configuration · TWO same-prompt generations identical in token
IDs and output bytes · clean unload, VRAM return, no Xid
```


---

# Amendment 5 — FINAL LANE TABLE, 2026-09-04

## C2 — DISQUALIFIED, preserved as evidence

Two same-prompt generations under greedy, seed 20260904 and identical configuration
produced **different token IDs and different output bytes**. Its definition stays in the
table and `lane_spec_fields` **refuses** to plan it. It is not repaired, not benchmarked,
and produces no numbers.

## D7a — promoted

One variable off C2 — draft cache **FP16** instead of quant 4/4 — with a **5/5
fresh-process deterministic witness** under the final prompt, sampler and token conditions.
It converged on `93f27fba8b718c…` / `7f86bd1d592844…`, **exactly one of the two sequences
C2 had been producing intermittently**. No further smoke window is required.

    Established: the quantized draft cache is implicated.
    NOT established: the mechanism.

## The six frozen lanes

| lane | configuration | question |
|---|---|---|
| **A** | production llama.cpp · UD-Q4_K_XL · MTP | current Maez baseline |
| **B1** | upstream 1.4.2 · EXL3 · MTP · q4/4 target+draft | version-matched control |
| **B2** | upstream 1.4.6 · EXL3 · MTP · q4/4 target+draft | upstream-version effect |
| **C1** | Mia 1.4.2 · EXL3 · MTP · q4/4 target+draft | fork effect |
| **D7a** | Mia · EXL3 · DFlash2 · **q4/4 target · FP16 draft** | deterministic DFlash2 |
| **C3** | Mia · EXL3 · DFlash2 · **NVFP4 target · FP16 draft** | shipped optimised |

## The contrasts, named for what they actually hold constant

```
B1 <-> C1    fork effect at matched version and MTP
B1 <-> B2    upstream 1.4.2 -> 1.4.6 effect
C1 <-> D7a   MTP subsystem vs deterministic DFlash2 subsystem,
             target weights and target KV held constant
D7a <-> C3   target-KV effect under otherwise identical DFlash2 configuration
A  <-> best  should Maez change inference stacks?
```

**C1 ↔ D7a is deliberately NOT called a drafter-architecture effect.** The draft subsystems
differ in both drafter and cache format, because the matched-cache DFlash2 configuration
failed determinism and is not deployable. The honest question is what the *deployable*
DFlash2 subsystem buys over the *deployable* MTP subsystem with the target held constant.

**D7a ↔ C3 is cleaner than the retired C2 ↔ C3**, which moved both caches at once. Here only
the target KV changes.

No matched-cache MTP lane was invented to make C1 ↔ D7a look symmetrical. That would
optimise the experiment for appearance over deployability — the instinct this arc has
already been burned by.
