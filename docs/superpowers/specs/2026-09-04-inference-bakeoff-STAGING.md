# Inference bakeoff — staging complete. NOT RUN.

Everything that does not require Maez's GPU is staged. The resident llama-server was never
touched: pid **2819** throughout, no restart, no Maez writes. Candidate Delivery stays live
and still waits for its natural witness.

## 1. Frozen production lane (`local/bakeoff/freeze/`)

```
model     Qwen3.8-27B-UD-Q4_K_XL.gguf
sha256    bee238bbeb3dc0a34bde4d0dedbaee1f98c009e8bb4226f03070054c12fb1372
          ^ MATCHES the value recorded in zz-b9596-cuda.conf
binary    llama.cpp b9596-cuda13.2-sm89
pid       2819, up since Wed 2026-09-02 14:04:14
flags     --ctx-size 40960 --parallel 1 --n-gpu-layers 999 -fa on
          --cache-type-k q4_0 --cache-type-v q4_0
          --spec-type draft-mtp --spec-draft-n-max 3 --kv-unified -fit off
env       CUDA_VISIBLE_DEVICES=0 · GGML_VK_VISIBLE_DEVICES= (empty)
          LD_LIBRARY_PATH=…/llama-b9596-cuda13.2-sm89:/usr/local/cuda-13.2/targets/x86_64-linux/lib
```

**Restore hazard, recorded:** the base unit and `mtp.conf` are **inert** and both name
**Qwen3.6**. Only `zz-b9596-cuda.conf` sorts last and wins. Editing the base unit changes
nothing; restoring by re-reading it would silently serve the wrong model.

## 2. Disk

| item | size |
|---|---|
| `models/Qwen3.8-27B-EXL3-3.5bpw` (target, 14.2 GB weights) | **15 GB** |
| `models/Qwen3.8-27B-DFlash2-EXL3-5.0bpw` (draft, 1.93B) | **1.4 GB** |
| `venv_b` (upstream) | 7.5 GB |
| `venv_c` (fork) | 7.6 GB |
| `src/exllamav3-upstream` v1.4.6 `499890c` | 369 MB |
| `src/exllamav3-mia` 1.4.2 `63b32f0` | 367 MB |
| **total staged** | **32 GB** · 456 GB free |

Nothing quantised locally; both EXL3 artifacts are the prebuilt Mia-AiLab releases.

## 3. Environment — both lanes built from source, identical toolchain

```
python 3.14.4 · torch 2.10.0+cu130 · nvcc 13.2 · TORCH_CUDA_ARCH_LIST=8.9
Lane B  upstream exllamav3 1.4.6   ext loads, CUDA available, RTX 4090 sm89
Lane C  fork     exllamav3 1.4.2   ext loads, CUDA available, RTX 4090 sm89
```

Both venvs are isolated; the host interpreter Maez runs in (`/usr/bin/python3.14`) and the
project `.venv` were not modified.

**Why both are source builds.** `torch 2.10.0` is the only cp314 CUDA build published, so
the one usable upstream wheel is `cu128`. Lane C must be built from source (the fork
publishes no releases) and a source build needs `nvcc` — but **no CUDA 12.x nvcc exists on
this host**, only 13.1/13.2. So cu128 was unreachable for C, and putting both lanes on
cu130 was the only configuration where they can share a toolchain at all.

**Build recipe, saved to `logs/include_flags.txt`.** Both host toolkits are **incomplete** —
13.1 and 13.2 ship core + `cublas` only, missing `cusparse`, `cusolver`, `cufft`, `curand`.
The working configuration is 14 include flags: host
`/usr/local/cuda-13.2/targets/x86_64-linux/include` **first**, then thirteen venv
`nvidia/*/include` dirs, injected via `NVCC_PREPEND_FLAGS`. Two traps, both hit and both
recorded: `CPATH` is honored by gcc but **ignored by nvcc's device pass**; and putting the
venv's CUDA 13.0 core headers ahead of host 13.2 trips cccl's
`"CUDA compiler and CUDA toolkit headers are incompatible"`. `cuda_runtime`, `cu13` and
`cublas` venv includes are deliberately excluded for that reason.

## 4. KV cache on sm89 — DEFERRED to the window

A constructor smoke test was run at `max_num_tokens=256` (fp16/fp8/int4/nvfp4 all
returned without raising). **It is being recorded as near-worthless and is not evidence of
support**, per the owner's ruling: allocating a 256-token cache exercises neither the
Triton kernel path nor any realistic memory behaviour, so "the constructor did not refuse"
is a different claim from "this format works here".

    A constructor that does not raise is not a working kernel.

The project's own support claim already stands on its own. Validation belongs **under the
real model during the maintenance window**, where the kernel path and memory behaviour are
actually exercised. Recorded here only so a later reader does not repeat the probe and
mistake it for a result.

Open for the window, unchanged: the GEMM kernels carry `__CUDA_ARCH__ > 890` branches, so
an Ada fallback path is likely and its cost is unknown.

## 5. Commands

**Lane C** — target + DFlash2 draft, per the model card:

```bash
cd local/bakeoff/src/exllamav3-mia
../../venv_c/bin/python tools/serve_openai.py --port 8090 \
  -m ../../models/Qwen3.8-27B-EXL3-3.5bpw \
  -dm ../../models/Qwen3.8-27B-DFlash2-EXL3-5.0bpw \
  -cq <fp8|nvfp4|q4> -cs <context>
```

**Lane B** — blocked on a harness question, see below.

## 6. Two decisions the owner should make before the window

**6a. Upstream v1.4.6 ships no OpenAI server.** `tools/serve_openai.py` exists **only in the
fork**. So B and C cannot be driven through the same HTTP path, and serving them
differently would confound the comparison. The clean option is an **identical in-process
harness** over the `Config/Model/Cache/Generator` API both packages expose, removing the
server as a variable entirely; Lane A stays on its native HTTP endpoint since llama.cpp has
no comparable in-process path. Alternative: pin B to the fork's server too, which measures
the fork's serving stack rather than upstream's.

**6b. The lanes differ by version as well as by fork.** Upstream is **1.4.6**; the fork is
**1.4.2**. As staged, B-vs-C conflates "fork vs upstream" with "1.4.6 vs 1.4.2". Building
upstream at **1.4.2** would isolate the fork's contribution exactly; keeping 1.4.6 measures
the realistic alternative available today. Both are defensible, but they answer different
questions.

## 7. Not done, deliberately

No 54 GB original-weight download, no local quantisation, no host torch touched, no
resident server restarted, no maintenance window taken.
