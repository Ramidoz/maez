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

LANES = {
    "A":  {"engine": "llama.cpp-b9596-cuda13.2-sm89", "venv": None,
           "transport": "http", "ttft_is_end_to_end": True,
           "source_commit": "b9596", "isolates": "production baseline"},
    "B1": {"engine": "exllamav3-upstream-1.4.2", "venv": f"{BASE}/venv_b1",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "5f3c537", "draft": "mtp",
           "isolates": "version-matched upstream control"},
    "B2": {"engine": "exllamav3-upstream-1.4.6", "venv": f"{BASE}/venv_b",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "499890c", "draft": "mtp",
           "isolates": "current upstream alternative"},
    "C1": {"engine": "exllamav3-fork-1.4.2", "venv": f"{BASE}/venv_c",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "63b32f0", "draft": "mtp",
           "isolates": "fork-only control"},
    "C2": {"engine": "exllamav3-fork-1.4.2", "venv": f"{BASE}/venv_c",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "63b32f0", "draft": "dflash2", "draft_path": DRAFT,
           "isolates": "DFlash2 effect"},
    "C3": {"engine": "exllamav3-fork-1.4.2", "venv": f"{BASE}/venv_c",
           "transport": "in_process", "ttft_is_end_to_end": False,
           "source_commit": "63b32f0", "draft": "dflash2", "draft_path": DRAFT,
           "cache_quant": "nvfp4", "optional": True,
           "isolates": "KV optimisation effect"},
}

# The order the window runs them in: production baseline first while the
# machine is coldest and the comparison most defensible, then the controls
# before the variants each is meant to explain.
LANE_ORDER = ("A", "B1", "B2", "C1", "C2", "C3")

CONTRASTS = {
    ("B1", "C1"): "fork effect",
    ("B1", "B2"): "upstream version effect",
    ("C1", "C2"): "DFlash2 effect",
    ("C2", "C3"): "KV optimisation effect",
}


def lane_spec_fields(lane: str, *, context_size: int, max_tokens: int,
                     env_sha256: str, model_sha256: str) -> dict:
    """Frozen constants + lane identity. The only place a LaneSpec is shaped."""
    if lane not in LANES:
        raise KeyError(f"unknown lane {lane!r}; frozen lanes are {sorted(LANES)}")
    if context_size not in CONTEXT_SIZES:
        raise ValueError(f"{context_size} is not a frozen context size {CONTEXT_SIZES}")
    if max_tokens not in OUTPUT_LIMITS:
        raise ValueError(f"{max_tokens} is not a frozen output limit {OUTPUT_LIMITS}")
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
