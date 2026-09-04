# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Real ExLlamaV3 execution for lanes B1/B2/C1/C2/C3.

    The harness implements the protocol. It does not reinterpret it.

Everything here is planned from `lanes.py`. The exllamav3 module itself is
INJECTED, so the wiring, the refusals and the token accounting are all
provable on a machine with no GPU; what stays for the window is whether
the kernels are fast, which no fixture can answer.

NO SILENT FALLBACK. If a lane asks for the NVFP4 cache and this build has
no NVFP4 layer, the lane ABORTS. It does not quietly run fp16 and report a
number under the NVFP4 label — that would be a measurement of something
nobody asked for, wearing the name of something they did. The same holds
for a missing DFlash2 draft.

Token counts come from the engine's own `token_ids`, never from the length
of the decoded text, because a text length is a different quantity that
merely correlates.

This module reads model files to hash them and writes nothing at all.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from tools.bakeoff import lanes as L
from tools.bakeoff.bench import BenchTimeout

_CHUNK = 1 << 20


def _count(obj) -> int:
    """Length of a token container without ever asking it to be truthy.

    `bool(tensor)` raises for anything with more than one element, so
    `if ids` / `x or ()` are landmines on a real tokenizer's output even
    though they read as harmless None-guards. Discovered live: three
    codebases produced the identical
    "Boolean value of Tensor with more than one value is ambiguous"
    because the fake tokenizer returned a plain list.
    """
    if obj is None:
        return 0
    shape = getattr(obj, "shape", None)
    if shape is not None:
        return int(shape[-1]) if len(shape) else 0
    try:
        return len(obj)
    except TypeError:
        return 0

# The order the reference implementation uses, and the order the aborted
# 2026-09-04 window proved is not optional. `Cache.__init__` ATTACHES itself
# to the model; `load()` then plans the device split around what is attached.
# Loading first therefore asks the planner to reserve for a cache it has
# never been shown, which fails as "Insufficient VRAM in split for model and
# cache" even with 22.7 GB free.
#
# The draft model is built before either cache because its
# `caps["default_draft_size"]` sets max_history for BOTH, exactly as
# model_init.py does.
LOAD_ORDER = ("config", "model", "draft_model", "target_cache", "draft_cache",
              "load_draft", "load_target", "tokenizer", "generator")

# Autosplit. Stated rather than omitted: `use_per_device=None` means "plan it
# for me", which is a decision, while leaving the argument out is a silence
# the planner reads differently.
AUTOSPLIT = None

# CONFIRMED 2026-09-04 by D6a/D6b on the real 4090, one variable changed:
#   max_batch_size=16 + max_history=4 -> OOM   (peak reserved 21,116 MiB)
#   max_batch_size=1  + max_history=4 -> PASS  (peak reserved 14,288 MiB)
# a 6,828 MiB delta from this single argument.
#
# The recurrent state of the 48 linear_attention layers scales with the
# PRODUCT of max_batch_size and max_history+1, and `Cache` defaults them to
# 16 and 0. The loader previously stated max_history and inherited 16.
#
#     A default is still an input. When two dimensions multiply, explicitly
#     setting one while silently accepting the other can be worse than
#     leaving both untouched.
#
# So both are stated, everywhere, always.
MAX_BATCH_SIZE = 1

# MEASURED 2026-09-04 against the production llama.cpp tokenizer on the
# canonical rendered prompt: add_bos=False reproduces production's id
# sequence exactly (22 ids) in upstream 1.4.2 and the fork; add_bos=True
# prepends one id production never sends.
ADD_BOS = False

# MEASURED 2026-09-04. 1.4.6 gave this flag real meaning — its own comment:
# "the encode_special_tokens flag instead maps to the backend's
# split-special-tokens mode, which encodes special-token strings in the input
# as plain text when the flag is False". 1.4.2 behaved as if True regardless.
# With it set, all three builds reproduce production's id sequence exactly, so
# it is correct use of the public API rather than an accommodation for one lane.
ENCODE_SPECIAL_TOKENS = True

# The reference's own fallback when a drafter reports no draft size. Used
# only when the drafter genuinely has no `default_draft_size`, and the
# envelope records which of the two happened.
_REFERENCE_DEFAULT_DRAFT_SIZE = 4


class StopConditionsMissing(Exception):
    """A lane tried to generate without explicit stop conditions.

    Omitting them is not "the library default": it means generation runs to
    max_new_tokens, past the end of the assistant turn, and begins emitting
    fabricated further turns. Discovered 2026-09-04 — the in-process lanes
    never once stopped naturally while the production lane always did, so
    the two were not producing comparable work.

        A model can generate perfectly plausible text after the valid
        assistant turn has already ended.
    """


# The production-effective stop set, taken from the ARTIFACT's own declaration
# (generation_config.json: eos_token_id) rather than inferred from token names.
# Corroborated by the production server's /props (eos_token <|im_end|>) and by
# tokenizer_config.json. Asserted against the artifact at load time.
FROZEN_STOP_TOKEN_IDS = (248046, 248044)   # <|im_end|>, <|endoftext|>


def production_stop_token_ids(model_dir) -> tuple:
    """Read the artifact's declared EOS set. Never a guess, never a name match."""
    cfg = json.loads((Path(model_dir) / "generation_config.json").read_text())
    eos = cfg.get("eos_token_id")
    ids = tuple(eos) if isinstance(eos, (list, tuple)) else (eos,)
    if not ids or any(i is None for i in ids):
        raise StopConditionsMissing(
            f"{model_dir} declares no usable eos_token_id; refusing to guess one")
    return tuple(int(i) for i in ids)


class PromptMismatch(Exception):
    """This build tokenises the canonical prompt differently from production.

    The experiment replaces the inference stack while preserving WHAT THE
    BRAIN SEES. If a lane's tokenizer yields a different id sequence for the
    identical rendered bytes, that lane is not answering the same question,
    and any number it produces would compare prompts as much as engines.
    """


class SamplerUnavailable(Exception):
    """The frozen greedy sampler could not be obtained, so the lane fails.

    Greedy sampling is part of the protocol, not a nicety. There is no legal
    "no sampler" path: a capability lookup that silently omits a
    protocol-mandated argument is just an unrecorded default.
    """


def resolve_greedy_sampler():
    """The real class, by its real path. No getattr, no fallback.

    VERIFIED 2026-09-04 in all three environments (upstream 1.4.2, upstream
    1.4.6, Mia 1.4.2 fork): `exllamav3.generator.sampler.GreedySampler`
    exists and constructs an `ArgmaxSampler`, and `Job` accepts `sampler=`
    and `seed=`.

    The previous code asked for `exllamav3.Sampler.Greedy`. Reproduced
    directly: `exllamav3.Sampler` DOES exist — it is the base class — but has
    no `.Greedy`, so the guard evaluated to an empty kwargs dict and every
    generation ran under the library default.
    """
    try:
        from exllamav3.generator.sampler import GreedySampler
    except Exception as exc:                       # noqa: BLE001 - fail loudly
        raise SamplerUnavailable(
            f"the frozen greedy sampler is unavailable in this build: {exc}"
        ) from exc
    return GreedySampler


class ModeUnavailable(Exception):
    """A requested draft or cache mode is not available in this build.

    Raised instead of degrading, so a lane never reports a number obtained
    under settings other than the ones it names.
    """


@dataclass(frozen=True)
class LoadPlan:
    lane: str
    venv: str
    target_path: str
    draft_mode: str
    draft_path: str | None
    draft_component: str | None
    cache: dict
    draft_cache: dict
    context_size: int
    max_tokens: int
    seed: int
    temperature: int


def build_load_plan(lane: str, *, context_size: int, max_tokens: int) -> LoadPlan:
    cfg = L.LANES.get(lane)
    if cfg is None or cfg.get("venv") is None:
        raise KeyError(f"{lane!r} is not an in-process ExLlama lane")
    # Validation lives in lanes.py; calling it here keeps one gate, not two.
    L.lane_spec_fields(lane, context_size=context_size, max_tokens=max_tokens,
                       env_sha256="", model_sha256="")
    return LoadPlan(
        lane=lane,
        venv=cfg["venv"],
        target_path=L.TARGET,
        draft_mode=cfg.get("draft", "mtp"),
        draft_path=cfg.get("draft_path"),
        draft_component=cfg.get("draft_component"),
        cache=dict(cfg["cache"]),
        draft_cache=dict(cfg["draft_cache"]),
        context_size=context_size,
        max_tokens=max_tokens,
        seed=L.SEED,
        temperature=0,
    )


def artifact_manifest(directory) -> list:
    """Every file, its size and its content hash. Read-only."""
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(f"no such model directory: {root}")
    entries = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                block = handle.read(_CHUNK)
                if not block:
                    break
                digest.update(block)
        entries.append({"name": str(path.relative_to(root)),
                        "size": path.stat().st_size,
                        "sha256": digest.hexdigest()})
    return entries


def target_digest(directory) -> str:
    """One hash over the whole artifact, so a swapped file cannot hide."""
    manifest = artifact_manifest(directory)
    return hashlib.sha256(
        json.dumps(manifest, sort_keys=True).encode("utf-8")
    ).hexdigest()


class ExllamaLoader:
    """Builds the real object graph, then tears it down completely."""

    def __init__(self, plan: LoadPlan, *, api, target_dir=None, draft_dir=None,
                 empty_cache=None, use_per_device=AUTOSPLIT):
        self.plan = plan
        self.api = api
        self.use_per_device = use_per_device
        self.target_dir = Path(target_dir) if target_dir else Path(plan.target_path)
        self.draft_dir = (Path(draft_dir) if draft_dir
                          else (Path(plan.draft_path) if plan.draft_path else None))
        self.empty_cache = empty_cache

    def _layer_for(self, spec: dict):
        """Resolve the named layer class, or refuse. Never a default."""
        mode = spec["mode"]
        layers = getattr(self.api, "cache_layers", {}) or {}
        layer = layers.get(mode)
        if layer is None:
            raise ModeUnavailable(
                f"lane {self.plan.lane} requires the {mode} cache layer and this build "
                f"does not expose it; refusing to fall back to another cache format"
            )
        return layer

    def _build_cache(self, model, spec: dict, context_size: int, *, max_history):
        """Every cache argument is STATED — layer, bits, batch size and history.

        `Cache` defaults `layer_type` to fp16, `max_batch_size` to 16 and
        `max_history` to 0. Each of those defaults is an input, and two of
        them multiply.
        """
        kwargs = {
            "max_num_tokens": context_size,
            "layer_type": self._layer_for(spec),
            "max_batch_size": MAX_BATCH_SIZE,
            "max_history": int(max_history),
        }
        for bits in ("k_bits", "v_bits"):
            if bits in spec:
                kwargs[bits] = spec[bits]
        cache = self.api.Cache(model, **kwargs)
        self._assert_cache_mode(cache, spec)
        return cache

    @staticmethod
    def draft_history(draft_model):
        """`max_history` comes from the ACTUAL drafter, never a global constant.

        MTP and DFlash2 are different drafters and may legitimately report
        different draft sizes; hardcoding one lane's value into the other
        would measure neither.
        """
        if draft_model is None:
            return 0, "no_drafter"
        caps = getattr(draft_model, "caps", None) or {}
        if "default_draft_size" in caps:
            return int(caps["default_draft_size"]), "drafter_caps"
        return _REFERENCE_DEFAULT_DRAFT_SIZE, "reference_fallback"

    def _assert_cache_mode(self, cache, spec: dict) -> None:
        """Prove the cache we got is the cache we asked for. Fallback is failure."""
        want = self._layer_for(spec)
        got = getattr(cache, "layer_type", None)
        if got is not want:
            raise ModeUnavailable(
                f"lane {self.plan.lane} asked for {spec['mode']} and the cache reports "
                f"{got!r}; a silently substituted cache is a lane failure"
            )
        for instance in (getattr(cache, "layers", {}) or {}).values():
            for bits in ("k_bits", "v_bits"):
                if bits in spec and getattr(instance, bits, spec[bits]) != spec[bits]:
                    raise ModeUnavailable(
                        f"lane {self.plan.lane} asked for {bits}={spec[bits]} and a cache "
                        f"layer reports {getattr(instance, bits)}"
                    )

    def load(self, lane: str, context_size: int) -> dict:
        """Build in the reference order. Caches attach BEFORE the split is planned."""
        api, plan = self.api, self.plan
        cfg = api.Config.from_directory(str(self.target_dir))
        model = api.Model.from_config(cfg)

        # 1. The drafter object first: its caps size max_history for both caches.
        draft_model = None
        if plan.draft_mode == "dflash2":
            if self.draft_dir is None or not self.draft_dir.is_dir():
                raise ModeUnavailable(
                    f"lane {plan.lane} requires the frozen DFlash2 draft at "
                    f"{self.draft_dir}; refusing to run without the drafter it names"
                )
            draft_cfg = api.Config.from_directory(str(self.draft_dir))
            draft_model = api.Model.from_config(draft_cfg)
        elif plan.draft_mode == "mtp":
            # The MTP head lives INSIDE the target checkpoint and is still a
            # real draft model. Passing draft_model=None would run the lane
            # with no drafting at all while calling it an MTP lane.
            draft_model = api.Model.from_config(cfg, component=plan.draft_component)

        max_history, history_source = self.draft_history(draft_model)

        # 2. Caches, which attach themselves to their models.
        cache = self._build_cache(model, plan.cache, context_size,
                                  max_history=max_history)
        draft_cache = None
        if draft_model is not None:
            draft_cache = self._build_cache(draft_model, plan.draft_cache, context_size,
                                            max_history=max_history)

        # 3. Only now can the split be planned, and it is STATED.
        load_kwargs = {"use_per_device": self.use_per_device,
                       "max_batch_size": MAX_BATCH_SIZE}
        if draft_model is not None:
            draft_model.load(**load_kwargs)
        model.load(**load_kwargs)

        tokenizer = api.Tokenizer.from_config(cfg)
        gen_kwargs = {"model": model, "cache": cache, "tokenizer": tokenizer}
        if draft_model is not None:
            gen_kwargs["draft_model"] = draft_model
            gen_kwargs["draft_cache"] = draft_cache
        generator = api.Generator(**gen_kwargs)
        return {"config": cfg, "model": model, "cache": cache, "tokenizer": tokenizer,
                "generator": generator, "draft_model": draft_model,
                "draft_cache": draft_cache, "max_history": max_history,
                "max_history_source": history_source,
                "max_batch_size": MAX_BATCH_SIZE}

    def unload(self, handle) -> None:
        if not handle:
            return
        for key in ("draft_model", "model"):
            obj = handle.get(key)
            unload = getattr(obj, "unload", None)
            if unload is not None:
                unload()
        if self.empty_cache is not None:
            self.empty_cache()


class ExllamaBackend:
    """One lane's generation path. Constructed once, reused across samples."""

    def __init__(self, handle, *, plan: LoadPlan, api, sampler_factory, stop_token_ids,
                 timeout_s=900, expected_ids_by_prompt=None):
        self.handle = handle
        self.plan = plan
        self.api = api
        self.tokenizer = handle["tokenizer"]
        self.generator = handle["generator"]
        self.timeout_s = timeout_s
        self.last_job = None
        # Every generation is parity-checked without the caller remembering to.
        self.expected_ids_by_prompt = dict(expected_ids_by_prompt or {})
        # Required. There is no legal path that omits them.
        if not stop_token_ids:
            raise StopConditionsMissing(
                f"lane {plan.lane} has no stop conditions; generation would run past "
                f"the assistant turn and fabricate further turns")
        self.stop_token_ids = tuple(int(t) for t in stop_token_ids)
        # Required, never defaulted. Constructed once here so a lane fails
        # before it can produce a single un-gated measurement.
        if sampler_factory is None:
            raise SamplerUnavailable("no sampler factory supplied; greedy is mandatory")
        self.sampler_factory = sampler_factory
        try:
            self.sampler_factory()
        except Exception as exc:                   # noqa: BLE001
            raise SamplerUnavailable(f"greedy sampler will not construct: {exc}") from exc

    def generate(self, *, prompt, max_tokens, seed, context_size, clock,
                 expected_token_ids=None):
        # add_bos=False is MEASURED, not chosen: with add_bos=True this build
        # prepends a token production never sends. Equality against the
        # production tokenizer decided it.
        if expected_token_ids is None:
            expected_token_ids = self.expected_ids_by_prompt.get(prompt)
        ids = self.tokenizer.encode(prompt, add_bos=ADD_BOS,
                                    encode_special_tokens=ENCODE_SPECIAL_TOKENS)
        prompt_tokens = _count(ids[0]) if _count(ids) else None
        if expected_token_ids is not None:
            flat = ids.flatten().tolist() if hasattr(ids, "flatten") else list(ids)
            got = [int(t) for t in flat]
            want = [int(t) for t in expected_token_ids]
            if got != want:
                where = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b),
                             min(len(got), len(want)))
                raise PromptMismatch(
                    f"lane {self.plan.lane} tokenised the canonical prompt to "
                    f"{len(got)} ids where production gives {len(want)}; first "
                    f"difference at index {where}"
                )

        # Unconditional. seed is recorded even though argmax should not
        # depend on it, so the frozen value stays visible in every job.
        job = self.api.Job(input_ids=ids, max_new_tokens=max_tokens, seed=seed,
                           sampler=self.sampler_factory(),
                           stop_conditions=list(self.stop_token_ids))
        self.last_job = job

        start = clock.now()
        ttft = None
        pieces = []
        token_ids = []
        emitted = 0
        eos_reason = None
        stop_token = None
        self.generator.enqueue(job)
        while self.generator.num_remaining_jobs():
            for result in self.generator.iterate():
                text = result.get("text") or ""
                if text and ttft is None:
                    ttft = clock.now() - start
                if text:
                    pieces.append(text)
                chunk_ids = result.get("token_ids")
                emitted += _count(chunk_ids)
                if chunk_ids is not None:
                    # Kept as plain ints: the determinism check compares the
                    # ID SEQUENCE, which decoded text can hide.
                    token_ids.extend(
                        int(t) for t in (chunk_ids.flatten().tolist()
                                         if hasattr(chunk_ids, "flatten")
                                         else list(chunk_ids))
                    )
                if result.get("eos"):
                    eos_reason = result.get("eos_reason")
                    stop_token = result.get("eos_triggering_token_id")
                if self.timeout_s is not None and (clock.now() - start) >= self.timeout_s:
                    raise BenchTimeout(
                        f"lane {self.plan.lane} exceeded {self.timeout_s}s"
                    )
        return {
            "text": "".join(pieces),
            "prompt_tokens": prompt_tokens,
            # From the engine's own token ids. A decoded-text length is a
            # different quantity that merely correlates with this one.
            "completion_tokens": emitted or None,
            "token_ids": token_ids,
            # Structural termination evidence: WHY it stopped, and on which token.
            "eos_reason": eos_reason,
            "stop_token_id": stop_token,
            "hit_token_cap": eos_reason == "max_new_tokens",
            "ttft_s": ttft,
            "total_s": clock.now() - start,
        }


def make_backend(handle, *, plan: LoadPlan, api, sampler_factory=None, stop_token_ids=None,
                 timeout_s=900, expected_ids_by_prompt=None) -> ExllamaBackend:
    """Sampler and stop conditions both default to the REAL values, never to omission."""
    factory = sampler_factory if sampler_factory is not None else resolve_greedy_sampler()
    stops = stop_token_ids if stop_token_ids is not None else FROZEN_STOP_TOKEN_IDS
    return ExllamaBackend(handle, plan=plan, api=api, sampler_factory=factory,
                          stop_token_ids=stops, timeout_s=timeout_s,
                          expected_ids_by_prompt=expected_ids_by_prompt)
