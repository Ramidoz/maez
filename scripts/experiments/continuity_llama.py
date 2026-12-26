"""Optional TEST_ONLY transport for the two authorized lane 11 files.

Call compare_local only from an isolated, network-denied development process.
There is no automatic discovery, online fallback, or resident model session.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from core.routing.llm_client import visible_content
from core.voice_continuity.runner import CandidateBrainEndpoint
from scripts.experiments.continuity_swap import Case, Frames, _cross

RELEASE = Path("/home/rohit/llama.cpp-release/llama-b9124")
MODELS = (
    Path("/home/rohit/maez/models/llamacpp/Qwen3.5-4B-Q4_K_M.gguf"),
    Path("/home/rohit/maez/models/llamacpp/vision/LFM2.5-VL-1.6B-Q4_0.gguf"),
)
# This distribution also contains Vulkan and RPC plugins. Only stage the
# executable, its $ORIGIN dependencies and CPU backends, never those plugins.
CPU_FILES = (
    "llama-completion",
    "libllama-common.so.0",
    "libllama.so.0",
    "libggml-base.so.0",
    "libggml.so.0",
    "libggml-cpu-alderlake.so",
    "libggml-cpu-x64.so",
)
CONTEXT = 768
PREDICT = 96
FLAGS = (
    "--offline",
    "--device",
    "none",
    "--gpu-layers",
    "0",
    "--fit",
    "off",
    "--no-kv-offload",
    "--no-op-offload",
    "--threads",
    "2",
    "--threads-batch",
    "2",
    "--poll",
    "0",
    "--ctx-size",
    str(CONTEXT),
    "--batch-size",
    "128",
    "--ubatch-size",
    "64",
    "--predict",
    str(PREDICT),
    "--temp",
    "0",
    "--no-warmup",
    "--no-context-shift",
    "--no-conversation",
    "--no-display-prompt",
    "--no-escape",
    "--verbose-prompt",
    "--color",
    "off",
    "--log-colors",
    "off",
)


def _headroom() -> dict:
    """Check memory limits, affinity and host load, not a CPU reservation."""
    mem = Path("/proc/meminfo").read_text().splitlines()
    available = next(
        int(line.split()[1]) * 1024 for line in mem if line.startswith("MemAvailable:")
    )
    group = Path("/sys/fs/cgroup")
    relative = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[1]
    for part in Path(relative).parts[1:]:
        group /= part
        if not group.is_dir():
            raise RuntimeError("cannot verify cgroup headroom")
        current = int((group / "memory.current").read_text())
        for limit in ("memory.max", "memory.high"):
            bound = (group / limit).read_text().strip()
            if bound != "max":
                available = min(available, int(bound) - current)
    cpus = len(os.sched_getaffinity(0))
    load = os.getloadavg()[0]
    if available < 8 * 1024**3 or cpus < 2 or load > 0.85 * cpus:
        raise RuntimeError("insufficient CPU or memory headroom")
    return {"available": available, "cpus": cpus, "load_1m": load}


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _identity(path: Path) -> tuple[int, ...]:
    stat = path.stat()
    if path.resolve() != path or not path.is_file():
        raise ValueError("regular model files required")
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _complete(binary: Path, model: Path, prompt: str, seed: int) -> tuple[str, dict]:
    receipt = _headroom()
    args = [
        "/usr/bin/nice",
        "-n",
        "15",
        str(binary),
        *FLAGS,
        "--model",
        str(model),
        "--seed",
        str(seed),
        "--prompt",
        prompt,
    ]
    with tempfile.TemporaryDirectory() as td:
        env = dict.fromkeys(
            (
                "HOME",
                "TMPDIR",
                "XDG_CACHE_HOME",
                "XDG_CONFIG_HOME",
                "XDG_STATE_HOME",
                "XDG_DATA_HOME",
                "XDG_RUNTIME_DIR",
                "LLAMA_CACHE",
            ),
            td,
        )
        env.update(
            PATH="/usr/bin:/bin",
            LANG="C.UTF-8",
            CUDA_VISIBLE_DEVICES="",
            VK_DRIVER_FILES="/dev/null",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            HF_HUB_OFFLINE="1",
        )
        start = time.monotonic()
        done = subprocess.run(
            args,
            cwd=Path(td),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=75,
            check=False,
        )
        elapsed = time.monotonic() - start
    if done.returncode:
        raise RuntimeError(f"llama-completion exited {done.returncode}")
    log = done.stderr.decode(errors="replace")
    before, delimiter, after = log.partition(f"main: prompt: '{prompt}'\n")
    tokens = re.match(r"main: number of tokens in prompt = (\d+)\n", after)
    if (
        not delimiter
        or not tokens
        or f"\nsampler seed: {seed}\n" not in after
        or "system_info: n_threads = 2 (n_threads_batch = 2)" not in before
        or "load_backend: loaded CPU backend from " not in before
        or f" tensors from {model} (version GGUF " not in before
    ):
        raise RuntimeError("unverified CPU, model, seed or prompt in completion receipt")
    if not 0 < int(tokens[1]) <= CONTEXT - PREDICT:
        raise RuntimeError("prompt does not leave the full generation budget")
    # b9124 appends console framing. Preserve raw byte hashes separately from
    # visible candidate text, including for a budget exhausted inside <think>.
    raw = done.stdout.decode("utf-8")
    if not raw.endswith("\n\n"):
        raise RuntimeError("missing b9124 console framing")
    marker = " [end of text]\n\n\n"
    eog = raw.endswith(marker)
    content = raw.removesuffix(marker if eog else "\n\n")
    visible = visible_content(content)
    # The production splitter handles one leading block. A second block is
    # ambiguous under this template, so do not publish it as candidate speech.
    ambiguous = any(tag in visible.casefold() for tag in ("<think>", "</think>"))
    if ambiguous:
        visible = ""
    status = "visible" if visible.strip() else "no_visible_text"
    return visible, {
        **receipt,
        "returncode": done.returncode,
        "elapsed_s": elapsed,
        "loaded_path": str(model),
        "prompt_tokens": int(tokens[1]),
        "seed": seed,
        "stop": "eog_marker" if eog else "budget_or_other",
        "output_status": "ambiguous_framing" if ambiguous else status,
        "reasoning_separated": visible != content,
        "stderr_sha256": hashlib.sha256(done.stderr).hexdigest(),
        "stdout_sha256": hashlib.sha256(done.stdout).hexdigest(),
    }


def compare_local(*, case: Case | Frames, seed: int = 37) -> dict:
    """Explicit opt-in only. Each S5 observation gets a new CPU process."""
    _headroom()
    states = {p: _identity(p) for p in MODELS}
    models = {str(p): _digest(p) for p in MODELS}
    if len(set(models.values())) != 2:
        raise ValueError("two distinct GGUF files required")
    endpoints = [
        CandidateBrainEndpoint(
            model=p.stem, model_path=str(p), runner_mode="local_candidate_subprocess"
        )
        for p in MODELS
    ]
    with tempfile.TemporaryDirectory() as td:
        stage = Path(td)
        for name in CPU_FILES:
            if (RELEASE / name).resolve().parent != RELEASE:
                raise ValueError("unexpected library source")
            shutil.copy(RELEASE / name, stage / name)
        release = {name: _digest(stage / name) for name in CPU_FILES}
        receipts = []

        def factory():
            def client(*, prompt, endpoint, seed, messages):
                model = Path(endpoint["model_path"])
                if _identity(model) != states[model]:
                    raise RuntimeError("model file changed before completion")
                text, receipt = _complete(stage / "llama-completion", model, prompt, seed)
                if _identity(model) != states[model]:
                    raise RuntimeError("model file changed during completion")
                receipts.append(receipt)
                return text

            return client

        result = _cross(
            reference=endpoints[0],
            replacement=endpoints[1],
            case=case,
            client_factory=factory,
            seed=seed,
            source="TEST_ONLY_local_GGUF",
        )
    first = {}
    slots = {s["id"]: s for s in result["blind"]["slots"]}
    for row, receipt in zip(result["rows"], receipts, strict=True):
        row["process"] = receipt
        if receipt["output_status"] != "visible":
            slots[row["slot"]]["reply"] = None
        key = row["brain"], row["history"]
        if key in first:
            prior = first[key]
            same = prior["stdout_sha256"] == receipt["stdout_sha256"]
            prior["raw_replay"] = receipt["raw_replay"] = (
                "identical_bytes" if same else "different_bytes"
            )
        else:
            first[key] = receipt
    return {**result, "models": models, "release": release, "flags": list(FLAGS)}
