# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Executor for the frozen bakeoff. One lane, one context, one process.

    The harness implements the protocol. It does not reinterpret it.

Every number this module uses comes from `lanes.py`, which encodes
fcff466. Nothing here defines a warmup count, a seed, a context size or an
output limit; if one appears in this file it is a bug, and a test asserts
their absence.

WHY ONE CONTEXT PER PROCESS. The protocol requires long-context runs to be
COLD. Looping over context sizes inside one process would leave the
previous run's cache warm and turn prefix reuse into a hidden variable, so
the loop lives in the caller and each cell gets a fresh interpreter.

WHY ABORTS STILL WRITE. A lane that dies half way has still measured
something true up to that point. Discarding it would leave the record
looking as though the lane was never attempted, which is a different and
false statement.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from tools.bakeoff import lanes as L
from tools.bakeoff.bench import (
    BenchTimeout,
    LaneSpec,
    RealClock,
    read_vram_mib,
    run_lane,
    serialize_lane,
)

RESULTS_ROOT = Path("/home/rohit/maez/local/bakeoff/results")

COLD_CONTEXT_NOTE = (
    "One context size per process: long-context runs must be COLD, so the "
    "caller restarts the interpreter between them rather than looping here."
)

# The frozen prompt set lives with the protocol, not with the executor, and
# each transport receives the form its own stack expects — see canonical.py.
from tools.bakeoff import canonical


class AbortRun(Exception):
    """The lane cannot continue. Carries whatever was measured before it stopped."""

    def __init__(self, message, *, partial=None):
        super().__init__(message)
        self.partial = partial


def resolve_lane(name: str) -> dict:
    if name not in L.LANES:
        raise KeyError(f"unknown lane {name!r}; frozen lanes are {sorted(L.LANES)}")
    return L.LANES[name]


def build_spec(lane: str, *, context_size: int, max_tokens: int,
               env_sha256: str, model_sha256: str) -> LaneSpec:
    """Straight through lanes.py, which is the only place settings exist."""
    return LaneSpec(**L.lane_spec_fields(
        lane, context_size=context_size, max_tokens=max_tokens,
        env_sha256=env_sha256, model_sha256=model_sha256,
    ))


def interpreter_for(lane: str):
    venv = resolve_lane(lane).get("venv")
    return None if venv is None else f"{venv}/bin/python"


def require_draft(lane: str) -> str:
    cfg = resolve_lane(lane)
    if cfg.get("draft") != "dflash2":
        raise AbortRun(f"lane {lane} is not a DFlash2 lane; refusing to attach a draft")
    path = cfg.get("draft_path")
    if path != L.DRAFT:
        raise AbortRun(f"lane {lane} draft is not the frozen artifact")
    return path


def require_nvfp4(lane: str) -> str:
    quant = (resolve_lane(lane).get("cache") or {}).get("mode")
    if quant != "nvfp4":
        raise AbortRun(f"lane {lane} does not declare the frozen NVFP4 cache setting")
    return quant


def results_path(arg, *, root=None):
    """Benchmark artifacts live under the results root and nowhere else.

    The root is injected rather than detected, the same way a witness sink
    is: a caller states where it may write, and the default is the real
    results directory.
    """
    root = Path(root) if root is not None else RESULTS_ROOT
    if arg is None:
        return root / "bakeoff.jsonl"
    p = Path(arg).resolve()
    root = root.resolve()
    if not (p == root or root in p.parents):
        raise ValueError(f"{p} is outside the results root {root}")
    return p


class LaneSession:
    """Load, hand over, then release — even when the body explodes."""

    def __init__(self, lane: str, context_size: int, *, loader):
        self.lane = lane
        self.context_size = context_size
        self.loader = loader
        self.handle = None

    def __enter__(self):
        try:
            self.handle = self.loader.load(self.lane, self.context_size)
        except Exception as exc:
            raise AbortRun(f"lane {self.lane} failed to load: {exc}") from exc
        return self.handle

    def __exit__(self, exc_type, exc, tb):
        if self.handle is not None:
            try:
                self.loader.unload(self.handle)
            finally:
                self.handle = None
        return False


def _http_backend(lane: str):
    from tools.bakeoff.backends import HttpChatBackend

    return HttpChatBackend("http://127.0.0.1:8080/v1/chat/completions", "qwen38-27b",
                           timeout_s=900)


def _default_exllama_loader(lane: str, spec: LaneSpec):
    """Built only when an in-process lane actually runs, inside its own venv."""
    from tools.bakeoff.exllama_loader import ExllamaLoader, build_load_plan

    try:
        import exllamav3 as api                      # present only in the lane's venv
    except ImportError as exc:
        raise AbortRun(
            f"lane {lane} must be launched with {interpreter_for(lane)}: {exc}"
        ) from exc
    import torch

    plan = build_load_plan(lane, context_size=spec.context_size,
                           max_tokens=spec.max_tokens)
    api.cache_layers = _cache_layers(api)
    return ExllamaLoader(plan, api=api, empty_cache=torch.cuda.empty_cache)


def _cache_layers(api) -> dict:
    """Whatever this build genuinely exposes. A missing entry is a refusal."""
    from exllamav3 import cache as cache_mod

    found = {}
    for name, attr in (("fp16", "CacheLayer_fp16"), ("fp8", "CacheLayer_fp8"),
                       ("nvfp4", "CacheLayer_nvfp4"), ("quant", "CacheLayer_quant")):
        layer = getattr(cache_mod, attr, None)
        if layer is not None:
            found[name] = layer
    return found


def execute_lane(*, spec: LaneSpec, lane: str, excluded=None, exllama=None,
                 sampler_factory=None) -> dict:
    """Default runner. Lane A over its production transport; the rest in process."""
    if resolve_lane(lane)["transport"] == "http":
        backend = _http_backend(lane)
        return run_lane(spec, backend, canonical.raw_prompts(), clock=RealClock(),
                        vram_reader=read_vram_mib, excluded=excluded)

    from tools.bakeoff.exllama_loader import make_backend

    loader = exllama if exllama is not None else _default_exllama_loader(lane, spec)
    with LaneSession(lane, spec.context_size, loader=loader) as handle:
        backend = make_backend(handle, plan=loader.plan, api=loader.api,
                               sampler_factory=sampler_factory,
                               expected_ids_by_prompt=canonical.expected_ids_by_prompt())
        return run_lane(spec, backend, canonical.rendered_prompts(), clock=RealClock(),
                        vram_reader=read_vram_mib, excluded=excluded)


def main(argv=None, *, runner=execute_lane, results_root) -> int:
    """`results_root` is REQUIRED, never defaulted.

    2026-09-04: seven unit-test stub records were found in the real
    benchmark sink because tests called main() and the root fell back to
    the production default. A results sink is an authority boundary, the
    same as a witness sink: only the execution composition may say where a
    process is allowed to write, and importing or invoking this module
    confers nothing.
    """
    ap = argparse.ArgumentParser(description="Execute one frozen bakeoff cell.")
    ap.add_argument("--lane", required=True, choices=sorted(L.LANES))
    ap.add_argument("--ctx", action="append", required=True, type=int,
                    help="exactly one frozen context size; " + COLD_CONTEXT_NOTE)
    ap.add_argument("--out", required=True, type=int)
    ap.add_argument("--results", default=None)
    ap.add_argument("--env-sha256", default="")
    ap.add_argument("--model-sha256", default="")
    ap.add_argument("--excluded", default=None)
    ns = ap.parse_args(argv)

    if len(ns.ctx) != 1:
        raise ValueError("exactly one --ctx per process. " + COLD_CONTEXT_NOTE)

    spec = build_spec(ns.lane, context_size=ns.ctx[0], max_tokens=ns.out,
                      env_sha256=ns.env_sha256, model_sha256=ns.model_sha256)
    out = results_path(ns.results, root=results_root)

    try:
        record = runner(spec=spec, lane=ns.lane, excluded=ns.excluded)
    except BenchTimeout as exc:
        raise AbortRun(f"lane {ns.lane} timed out: {exc}") from exc
    except AbortRun as exc:
        if exc.partial:
            salvaged = dict(exc.partial)
            salvaged["aborted"] = True
            salvaged["abort_reason"] = str(exc)
            serialize_lane(salvaged, out)
        raise

    record = dict(record)
    record.setdefault("aborted", False)
    serialize_lane(record, out)
    return 0


if __name__ == "__main__":                       # pragma: no cover
    # The CLI is the composition that grants the real results root.
    raise SystemExit(main(results_root=RESULTS_ROOT))
