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
