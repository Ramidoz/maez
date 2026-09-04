# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The six frozen lanes of fcff466, as data.

    The harness implements the protocol. It does not reinterpret it.

So the lane table is declarative and tested: the window runs a name, not an
improvised command line. Every field that fcff466 froze appears here once.
"""
from __future__ import annotations

BASE = "/home/rohit/maez/local/bakeoff"
TARGET = f"{BASE}/models/Qwen3.8-27B-EXL3-3.5bpw"
DRAFT = f"{BASE}/models/Qwen3.8-27B-DFlash2-EXL3-5.0bpw"

# Frozen by fcff466. Changing any of these invalidates comparability.
SEED = 20260904
WARMUPS = 3
MEASURED = 20
OUTPUT_LIMITS = (128, 512)
CONTEXT_SIZES = (40960, 81920, 131072)
CONCURRENCY = 1

# KV CACHE, PINNED. `Cache` defaults to fp16, which cannot reach 80k on a 24 GB
# card, and a default would differ silently between builds — so every cache in
# the comparison lanes is stated, never inherited.
#
# 4/4 is the common denominator: upstream and fork both expose CacheLayer_quant,
# it leaves headroom for 40k/80k/128k, and no fork-only KV feature contaminates
# the B-vs-C contrast. It is 4-bit-CLASS, not the same implementation as the
# production lane's q4_0 — that comparison is a whole-stack question, not a
# one-variable one.
KV_COMMON = {"mode": "quant", "k_bits": 4, "v_bits": 4}

# C3 follows the shipped optimised recipe exactly. In the reference, the nvfp4
# and fp8 branches keep the DRAFT cache at fp16 — "its semantics are
# parity-pinned" — while the quant branch applies the same bits to both. So
# C2 -> C3 changes the target KV *and* the draft KV, and that is recorded
# rather than hidden.
KV_NVFP4 = {"mode": "nvfp4"}
KV_FP16 = {"mode": "fp16"}

LANES = {
    "A":  {"engine": "llama.cpp-b9596-cuda13.2-sm89", "venv": None,
           "transport": "http", "ttft_is_end_to_end": True,
           "source_commit": "b9596", "isolates": "production baseline"},
    "B1": {"engine": "exllamav3-upstream-1.4.2", "venv": f"{BASE}/venv_b1",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "5f3c537",
           "draft": "mtp", "draft_component": "mtp", "draft_path": None,
           "cache": KV_COMMON, "draft_cache": KV_COMMON,
           "isolates": "version-matched upstream control"},
    "B2": {"engine": "exllamav3-upstream-1.4.6", "venv": f"{BASE}/venv_b",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "499890c",
           "draft": "mtp", "draft_component": "mtp", "draft_path": None,
           "cache": KV_COMMON, "draft_cache": KV_COMMON,
           "isolates": "current upstream alternative"},
    "C1": {"engine": "exllamav3-fork-1.4.2", "venv": f"{BASE}/venv_c",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "63b32f0",
           "draft": "mtp", "draft_component": "mtp", "draft_path": None,
           "cache": KV_COMMON, "draft_cache": KV_COMMON,
           "isolates": "fork-only control"},
    # DISQUALIFIED 2026-09-04. Two same-prompt generations under greedy, seed
    # 20260904 and identical configuration produced different token IDs and
    # different output bytes. Definition preserved as evidence; it may not run.
    "C2": {"engine": "exllamav3-fork-1.4.2", "venv": f"{BASE}/venv_c",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "63b32f0",
           "draft": "dflash2", "draft_component": None, "draft_path": DRAFT,
           "cache": KV_COMMON, "draft_cache": KV_COMMON,
           "disqualified": "nondeterministic under frozen greedy conditions "
                           "with a quantized DFlash2 draft KV",
           "isolates": "RETIRED — superseded by D7a"},
    # Promoted from diagnostic after a 5/5 fresh-process deterministic witness
    # under the final prompt, sampler and token conditions. One variable off
    # C2: the draft cache is FP16, which is also the shipped recipe's value.
    "D7a": {"engine": "exllamav3-fork-1.4.2", "venv": f"{BASE}/venv_c",
            "transport": "in_process", "ttft_is_end_to_end": False,
            "source_commit": "63b32f0",
            "draft": "dflash2", "draft_component": None, "draft_path": DRAFT,
            "cache": KV_COMMON, "draft_cache": KV_FP16,
            "isolates": "deterministic DFlash2 configuration"},
    "C3": {"engine": "exllamav3-fork-1.4.2", "venv": f"{BASE}/venv_c",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "63b32f0",
           "draft": "dflash2", "draft_component": None, "draft_path": DRAFT,
           # The shipped optimised recipe: nvfp4 target, draft held at fp16.
           "cache": KV_NVFP4, "draft_cache": KV_FP16, "optional": True,
           "isolates": "KV optimisation effect"},
}

# The order the window runs them in: production baseline first while the
# machine is coldest and the comparison most defensible, then the controls
# before the variants each is meant to explain.
LANE_ORDER = ("A", "B1", "B2", "C1", "D7a", "C3")

# Each contrast is named for what it ACTUALLY holds constant, not for the
# tidier claim. C1 vs D7a is not a pure drafter-architecture effect: the draft
# subsystems necessarily differ in cache format too, because the matched-cache
# DFlash2 configuration failed determinism and is not deployable.
CONTRASTS = {
    ("B1", "C1"): "fork effect at matched version and MTP",
    ("B1", "B2"): "upstream 1.4.2 -> 1.4.6 effect",
    ("C1", "D7a"): "MTP subsystem vs deterministic DFlash2 subsystem, "
                   "target weights and target KV held constant",
    ("D7a", "C3"): "target-KV effect under otherwise identical DFlash2 "
                   "configuration: quant 4/4 vs NVFP4",
}

DISQUALIFIED = {name: cfg["disqualified"] for name, cfg in LANES.items()
                if cfg.get("disqualified")}


def lane_spec_fields(lane: str, *, context_size: int, max_tokens: int,
                     env_sha256: str, model_sha256: str) -> dict:
    """Frozen constants + lane identity. The only place a LaneSpec is shaped."""
    if lane not in LANES:
        raise KeyError(f"unknown lane {lane!r}; frozen lanes are {sorted(LANES)}")
    if context_size not in CONTEXT_SIZES:
        raise ValueError(f"{context_size} is not a frozen context size {CONTEXT_SIZES}")
    if max_tokens not in OUTPUT_LIMITS:
        raise ValueError(f"{max_tokens} is not a frozen output limit {OUTPUT_LIMITS}")
    if LANES[lane].get("disqualified"):
        raise ValueError(f"lane {lane} is disqualified: {LANES[lane]['disqualified']}")
    cfg = LANES[lane]
    return {
        "lane": lane,
        "engine": cfg["engine"],
        "source_commit": cfg["source_commit"],
        "env_sha256": env_sha256,
        "model_sha256": model_sha256,
        "warmups": WARMUPS,
        "measured": MEASURED,
        "seed": SEED,
        "max_tokens": max_tokens,
        "context_size": context_size,
        "ttft_is_end_to_end": cfg["ttft_is_end_to_end"],
    }
