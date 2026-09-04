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
