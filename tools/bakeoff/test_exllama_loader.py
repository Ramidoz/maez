# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""ExLlama loader — everything provable without allocating a single byte of VRAM.

The exllamav3 API is INJECTED, so the wiring, the refusals and the
accounting are all testable on a machine with no GPU at all. What cannot
be tested here is whether the kernels are fast; that is the window's job.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import torch

from tools.bakeoff import lanes as L
from tools.bakeoff.bench import BenchTimeout, FakeClock
from tools.bakeoff.exllama_loader import (
    AUTOSPLIT,
    LOAD_ORDER,
    ExllamaLoader,
    LoadPlan,
    ModeUnavailable,
    artifact_manifest,
    build_load_plan,
    make_backend,
    target_digest,
)

ROOT = Path(__file__).resolve().parents[2]


# ---------------- a fake exllamav3, shaped like the real one ----------------

class _Cfg:
    def __init__(self, d): self.directory = d


class LoadContractViolation(RuntimeError):
    """The fake refuses what the reference implementation's own call site does.

    These rules encode CONFORMANCE TO THE REFERENCE, not a diagnosed defect.
    The causal story they were first written for — that load-order caused the
    aborted window — was retracted once the raising line was found. A hostile
    mock built on an unverified hypothesis only enforces the hypothesis, so
    what it enforces here is stated as what it is: the order model_init.py
    uses, and arguments stated rather than omitted.
    """


class _Model:
    WEIGHT_GB = 14.2

    DRAFT_SIZES = {"mtp": 4, None: 7}         # different drafters, different sizes

    def __init__(self, cfg, component=None):
        self.cfg, self.component = cfg, component
        self.loaded = self.unloaded = False
        self.load_kwargs = None
        self.caches = []                      # Cache.__init__ attaches here
        self.caps = {"default_draft_size": self.DRAFT_SIZES.get(component, 7)}

    def load(self, **kw):
        if "use_per_device" not in kw:
            raise LoadContractViolation(
                "load() must STATE use_per_device; omitting it is not the same as auto")
        if not self.caches:
            raise LoadContractViolation(
                "load() called before any cache was constructed: the split cannot "
                "reserve for a cache it has not been shown")
        split = kw["use_per_device"]
        if split is not None:
            need = self.WEIGHT_GB + sum(c.gb for c in self.caches)
            if sum(split) < need:
                raise LoadContractViolation(
                    f"Insufficient VRAM in split for model and cache: "
                    f"{sum(split)} < {need}")
        self.load_kwargs = kw
        self.loaded = True

    def unload(self): self.unloaded = True


class _Layer:
    def __init__(self, k_bits=None, v_bits=None):
        self.k_bits, self.v_bits = k_bits, v_bits


class _Cache:
    def __init__(self, model, max_num_tokens=None, layer_type=None, k_bits=None,
                 v_bits=None, **kw):
        if layer_type is None:
            raise LoadContractViolation(
                "cache constructed with no layer_type: the real Cache would silently "
                "default to fp16")
        # MEASURED contract (D6a/D6b, 2026-09-04): max_batch_size and
        # max_history multiply into the recurrent state of the 48 linear
        # layers. Real defaults are 16 and 0; stating one and inheriting the
        # other cost 6,828 MiB and OOMed the load.
        for required in ("max_batch_size", "max_history"):
            if required not in kw:
                raise LoadContractViolation(
                    f"cache constructed without {required}: it defaults, and it "
                    f"multiplies with the other dimension")
        self.max_batch_size = kw["max_batch_size"]
        self.max_history = kw["max_history"]
        self.model, self.max_num_tokens, self.layer_type, self.kw = \
            model, max_num_tokens, layer_type, kw
        self.k_bits, self.v_bits = k_bits, v_bits
        self.layers = {0: _Layer(k_bits, v_bits)}
        bits = k_bits or (16 if layer_type == "L_fp16" else 4)
        self.gb = max_num_tokens * bits * 2 / 8 / 1e9 * 12
        model.caches.append(self)             # attach, as the real Cache does


class _Tok:
    """Returns a real TENSOR, as the library does.

    The permissive version returned a plain list, where `if ids` is
    harmless — so three codebases had to fail live to reveal a truthiness
    landmine the mock had made invisible.
    """

    def __init__(self, cfg): self.cfg = cfg

    def encode(self, text, **kw):
        return torch.ones((1, max(1, len(text) // 4)), dtype=torch.long)


class _Gen:
    def __init__(self, **kw):
        self.kw = kw
        if not kw["model"].loaded:
            raise LoadContractViolation("generator built on an unloaded model")
        self.jobs = []
        self.chunks = [("he", 1), ("llo", 1), (" world", 2)]
        self.raise_on_iterate = None
        self.clock = None
        self.eos_reason = "stop_token"
        self.stop_token = 248046
    def enqueue(self, job): self.jobs.append(job)
    def iterate(self):
        if self.raise_on_iterate:
            raise self.raise_on_iterate
        for text, n in self.chunks:
            if self.clock is not None:
                self.clock.advance(0.05)
            # token_ids as a TENSOR, like the real generator
            yield {"text": text, "token_ids": torch.zeros(n, dtype=torch.long)}
        yield {"text": "", "token_ids": torch.zeros(0, dtype=torch.long),
               "eos": True, "eos_reason": self.eos_reason,
               "eos_triggering_token_id": self.stop_token}
        self.jobs.clear()
    def num_remaining_jobs(self): return len(self.jobs)


class _Api:
    """Stands in for the exllamav3 module, and refuses what it refuses."""

    def __init__(self, *, nvfp4=True):
        self.Config = type("Config", (), {"from_directory": staticmethod(lambda d: _Cfg(d))})
        self.Model = type("Model", (), {"from_config": staticmethod(_Model)})
        self.Cache = _Cache
        self.Tokenizer = type("Tokenizer", (), {"from_config": staticmethod(_Tok)})
        self.Generator = _Gen
        self.Job = lambda **kw: dict(kw)
        # MIRRORS REALITY (verified in all three builds): the root exposes a
        # base `Sampler` class that has NO `.Greedy`. The old fake invented
        # `Sampler.Greedy`, which made the silent-omission branch unreachable
        # in tests while production always took it.
        self.Sampler = type("Sampler", (), {})
        self.cache_layers = {"fp16": "L_fp16", "fp8": "L_fp8", "quant": "L_quant"}
        if nvfp4:
            self.cache_layers["nvfp4"] = "L_nvfp4"


# ---------------- plan: only what lanes.py already holds ----------------

def test_each_lane_plans_the_frozen_target():
    for lane in ("B1", "B2", "C1", "D7a", "C3"):
        p = build_load_plan(lane, context_size=40960, max_tokens=128)
        assert p.target_path == L.TARGET, "every ExLlama lane uses one target"


def test_b1_and_b2_plan_their_own_upstream_environments():
    assert build_load_plan("B1", context_size=40960, max_tokens=128).venv.endswith("venv_b1")
    assert build_load_plan("B2", context_size=40960, max_tokens=128).venv.endswith("venv_b")


def test_c1_plans_the_fork_with_the_mtp_head_as_its_drafter():
    p = build_load_plan("C1", context_size=40960, max_tokens=128)
    assert p.venv.endswith("venv_c") and p.draft_mode == "mtp"
    assert p.draft_path is None, "the MTP head lives inside the target checkpoint"
    assert p.draft_component == "mtp", "but it is still a real draft model"
    assert p.cache == L.KV_COMMON and p.draft_cache == L.KV_COMMON


def test_d7a_plans_the_identical_target_plus_the_frozen_dflash2_draft():
    c1 = build_load_plan("C1", context_size=40960, max_tokens=128)
    d = build_load_plan("D7a", context_size=40960, max_tokens=128)
    assert d.target_path == c1.target_path and d.venv == c1.venv
    assert d.draft_mode == "dflash2" and d.draft_path == L.DRAFT
    assert d.cache == L.KV_COMMON, "target KV held constant against C1"
    assert d.draft_cache == L.KV_FP16, "the draft cache is the deployable FP16"


def test_c3_plans_dflash2_plus_the_frozen_nvfp4_cache():
    c2 = build_load_plan("D7a", context_size=40960, max_tokens=128)
    c3 = build_load_plan("C3", context_size=40960, max_tokens=128)
    assert (c3.target_path, c3.draft_path, c3.draft_mode) == \
           (c2.target_path, c2.draft_path, c2.draft_mode)
    assert c3.cache == L.KV_NVFP4, "the target KV is the intended change"
    assert c3.draft_cache == L.KV_FP16, (
        "and the shipped recipe holds the draft at fp16 — so C2->C3 moves TWO caches")


def test_lane_a_has_no_exllama_plan():
    with pytest.raises(KeyError):
        build_load_plan("A", context_size=40960, max_tokens=128)


def test_unfrozen_context_or_output_is_refused_at_plan_time():
    for kw in (dict(context_size=50000, max_tokens=128), dict(context_size=40960, max_tokens=7)):
        with pytest.raises(ValueError):
            build_load_plan("B1", **kw)


def test_the_plan_carries_the_frozen_seed_and_greedy_sampling():
    p = build_load_plan("B1", context_size=81920, max_tokens=512)
    assert p.seed == L.SEED and p.temperature == 0
    assert p.context_size == 81920 and p.max_tokens == 512


# ---------------- model identity ----------------

def test_artifact_manifest_records_every_file_with_size_and_hash(tmp_path):
    (tmp_path / "config.json").write_text('{"a":1}')
    (tmp_path / "model-00001.safetensors").write_bytes(b"\x00" * 2048)
    m = artifact_manifest(tmp_path)
    assert {e["name"] for e in m} == {"config.json", "model-00001.safetensors"}
    assert all(len(e["sha256"]) == 64 and e["size"] > 0 for e in m)


def test_target_digest_is_stable_and_changes_with_content(tmp_path):
    (tmp_path / "config.json").write_text('{"a":1}')
    first = target_digest(tmp_path)
    assert first == target_digest(tmp_path)
    (tmp_path / "config.json").write_text('{"a":2}')
    assert target_digest(tmp_path) != first


def test_target_digest_notices_an_added_or_removed_file(tmp_path):
    (tmp_path / "config.json").write_text("{}")
    base = target_digest(tmp_path)
    (tmp_path / "extra.bin").write_bytes(b"x")
    assert target_digest(tmp_path) != base


def test_a_missing_target_directory_is_refused(tmp_path):
    with pytest.raises(FileNotFoundError):
        target_digest(tmp_path / "nope")


# ---------------- construction order and cleanup ----------------

def test_load_builds_config_model_cache_tokenizer_generator(tmp_path):
    api = _Api()
    h = ExllamaLoader(build_load_plan("C1", context_size=40960, max_tokens=128),
                      api=api, target_dir=tmp_path).load("C1", 40960)
    assert isinstance(h["model"], _Model) and h["model"].loaded is True
    assert isinstance(h["cache"], _Cache) and h["cache"].max_num_tokens == 40960
    assert isinstance(h["tokenizer"], _Tok)
    assert isinstance(h["generator"], _Gen)


def test_unload_releases_the_model_and_empties_the_cache(tmp_path):
    freed = []
    api = _Api()
    ld = ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                       api=api, target_dir=tmp_path, empty_cache=lambda: freed.append(1))
    h = ld.load("B1", 40960)
    ld.unload(h)
    assert h["model"].unloaded is True and freed == [1]


def test_unload_is_safe_to_call_when_load_never_completed(tmp_path):
    ld = ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                       api=_Api(), target_dir=tmp_path)
    ld.unload(None)          # must not raise


# ---------------- draft and cache modes never silently fall back ----------------

def test_c3_requests_the_nvfp4_layer_type_explicitly(tmp_path):
    api = _Api(nvfp4=True)
    h = ExllamaLoader(build_load_plan("C3", context_size=40960, max_tokens=128),
                      api=api, target_dir=tmp_path).load("C3", 40960)
    assert h["cache"].layer_type == "L_nvfp4"


def test_a_missing_nvfp4_layer_aborts_rather_than_falling_back(tmp_path):
    api = _Api(nvfp4=False)
    with pytest.raises(ModeUnavailable) as e:
        ExllamaLoader(build_load_plan("C3", context_size=40960, max_tokens=128),
                      api=api, target_dir=tmp_path).load("C3", 40960)
    assert "nvfp4" in str(e.value)


def test_every_comparison_lane_states_its_cache_and_never_inherits_one(tmp_path):
    """Each lane gets exactly the caches its definition names — no defaults.

    The MTP lanes are quant 4/4 on both. D7a holds the TARGET at quant 4/4
    (matching them, so C1 <-> D7a keeps target KV constant) while its draft
    cache is FP16, which is the deployable value and the one that restored
    determinism. C3 changes only the target to NVFP4.
    """
    expected = {"B1": ("L_quant", "L_quant"), "B2": ("L_quant", "L_quant"),
                "C1": ("L_quant", "L_quant"), "D7a": ("L_quant", "L_fp16"),
                "C3": ("L_nvfp4", "L_fp16")}
    for lane, (tgt, drf) in expected.items():
        h = ExllamaLoader(build_load_plan(lane, context_size=40960, max_tokens=128),
                          api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load(lane, 40960)
        assert h["cache"].layer_type == tgt, f"{lane} target"
        assert h["draft_cache"].layer_type == drf, f"{lane} draft"
        if tgt == "L_quant":
            assert (h["cache"].k_bits, h["cache"].v_bits) == (4, 4), lane


def test_c3_holds_its_draft_cache_at_fp16_per_the_shipped_recipe(tmp_path):
    h = ExllamaLoader(build_load_plan("C3", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load("C3", 40960)
    assert h["cache"].layer_type == "L_nvfp4"
    assert h["draft_cache"].layer_type == "L_fp16"


def test_a_substituted_cache_layer_is_a_lane_failure(tmp_path):
    api = _Api()
    class _Swapping(_Cache):
        def __init__(self, model, **kw):
            super().__init__(model, **kw)
            self.layer_type = "L_fp16"        # silently not what was asked for
    api.Cache = _Swapping
    with pytest.raises(ModeUnavailable) as e:
        ExllamaLoader(build_load_plan("C1", context_size=40960, max_tokens=128),
                      api=api, target_dir=tmp_path).load("C1", 40960)
    assert "silently substituted" in str(e.value)


def test_wrong_bit_widths_are_a_lane_failure(tmp_path):
    api = _Api()
    class _WrongBits(_Cache):
        def __init__(self, model, **kw):
            super().__init__(model, **kw)
            self.layers = {0: _Layer(8, 8)}
    api.Cache = _WrongBits
    with pytest.raises(ModeUnavailable) as e:
        ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                      api=api, target_dir=tmp_path).load("B1", 40960)
    assert "k_bits" in str(e.value)


def test_c2_loads_a_second_model_for_the_draft(tmp_path):
    h = ExllamaLoader(build_load_plan("D7a", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load("D7a", 40960)
    assert h["draft_model"] is not None and h["draft_model"].loaded is True
    assert h["generator"].kw.get("draft_model") is h["draft_model"]


def test_mtp_lanes_build_a_real_draft_model_from_the_target_config(tmp_path):
    """draft_model=None would run these lanes with no drafting while calling them MTP."""
    for lane in ("B1", "B2", "C1"):
        h = ExllamaLoader(build_load_plan(lane, context_size=40960, max_tokens=128),
                          api=_Api(), target_dir=tmp_path).load(lane, 40960)
        assert h["draft_model"] is not None and h["draft_model"].loaded is True
        assert h["draft_model"].component == "mtp"
        assert h["generator"].kw["draft_model"] is h["draft_model"]
        assert h["generator"].kw["draft_cache"] is h["draft_cache"]


def test_a_missing_draft_directory_aborts_rather_than_running_without_it(tmp_path):
    with pytest.raises(ModeUnavailable) as e:
        ExllamaLoader(build_load_plan("D7a", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path,
                      draft_dir=tmp_path / "absent").load("D7a", 40960)
    assert "dflash2" in str(e.value).lower() or "draft" in str(e.value).lower()


# ---------------- generation: bytes, seed, accounting, timing ----------------

class _FakeGreedy:
    """Stands in for exllamav3.generator.sampler.GreedySampler."""


def _backend(tmp_path, lane="B1", api=None, sampler_factory=_FakeGreedy):
    api = api or _Api()
    ld = ExllamaLoader(build_load_plan(lane, context_size=40960, max_tokens=128),
                       api=api, target_dir=tmp_path, draft_dir=tmp_path)
    return make_backend(ld.load(lane, 40960), plan=ld.plan, api=api,
                        sampler_factory=sampler_factory), api


def test_the_prompt_reaches_the_tokenizer_byte_identical(tmp_path):
    b, _ = _backend(tmp_path)
    seen = []
    b.tokenizer.encode = lambda t, **kw: (seen.append(t),
                                          torch.ones((1, 3), dtype=torch.long))[1]
    b.generate(prompt="exact\tbytes\n", max_tokens=128, seed=L.SEED,
               context_size=40960, clock=FakeClock())
    assert seen == ["exact\tbytes\n"]


def test_the_job_carries_the_frozen_seed_and_output_limit(tmp_path):
    b, _ = _backend(tmp_path)
    b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
               clock=FakeClock())
    job = b.generator.jobs[0] if b.generator.jobs else b.last_job
    assert job["seed"] == L.SEED and job["max_new_tokens"] == 128


def test_generated_tokens_are_counted_from_the_engine_not_the_text(tmp_path):
    b, _ = _backend(tmp_path)
    r = b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock())
    assert r["completion_tokens"] == 4, "1 + 1 + 2 token_ids, not len(text)"
    assert r["text"] == "hello world"


def test_ttft_is_the_first_chunk_and_precedes_total(tmp_path):
    clock = FakeClock()
    b, _ = _backend(tmp_path)
    b.generator.clock = clock
    r = b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960, clock=clock)
    assert r["ttft_s"] is not None and r["ttft_s"] < r["total_s"]


def test_prompt_tokens_come_from_the_tokenizer(tmp_path):
    b, _ = _backend(tmp_path)
    b.tokenizer.encode = lambda t, **kw: torch.ones((1, 17), dtype=torch.long)
    r = b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock())
    assert r["prompt_tokens"] == 17


# ---------------- failure propagation ----------------

def test_an_engine_fault_surfaces_and_run_lane_marks_the_lane(tmp_path):
    from tools.bakeoff.bench import STATUS_FAILED, run_lane
    b, api = _backend(tmp_path)
    b.generator.raise_on_iterate = RuntimeError("cuda fault")
    spec = __import__("tools.bakeoff.run", fromlist=["build_spec"]).build_spec(
        "B1", context_size=40960, max_tokens=128, env_sha256="e", model_sha256="m")
    import dataclasses
    rec = run_lane(dataclasses.replace(spec, warmups=0, measured=2), b, ["p"],
                   clock=FakeClock())
    assert rec["status"] == STATUS_FAILED and rec["decode_tok_s_median"] is None


def test_a_deadline_becomes_a_bench_timeout(tmp_path):
    b, _ = _backend(tmp_path)
    b.timeout_s = 0.0
    with pytest.raises(BenchTimeout):
        b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock())


# ---------------- the loader writes nothing ----------------

def test_the_loader_writes_nothing_anywhere():
    import ast
    path = ROOT / "tools/bakeoff/exllama_loader.py"
    src = path.read_text()
    for banned in (".write(", "mkdir", "serialize", "/home/rohit/maez/logs",
                   "/home/rohit/maez/memory", "core.memory", "core.cognition", "chroma"):
        assert banned not in src, f"loader must not {banned!r}"
    # hashing a model requires READING it; assert every open is read-only
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name == "open":
                modes = [a.value for a in node.args if isinstance(a, ast.Constant)]
                modes += [k.value.value for k in node.keywords
                          if k.arg == "mode" and isinstance(k.value, ast.Constant)]
                assert modes, "an open() with no explicit mode defaults to text-read; be explicit"
                for m in modes:
                    assert set(m) <= set("rb"), f"loader opened with mode {m!r}"


# ---------------- the contract the aborted window discovered ----------------

def test_the_documented_load_order_is_the_reference_order():
    assert LOAD_ORDER == ("config", "model", "draft_model", "target_cache",
                          "draft_cache", "load_draft", "load_target",
                          "tokenizer", "generator")


def test_load_happens_after_every_cache_is_constructed(tmp_path):
    """Enforces REFERENCE-CONFORMANT construction order.

    Framing amended 2026-09-04: this was written believing load-order was the
    cause of the first aborted window. That causal claim was RETRACTED — the
    real message came from an OOM fallthrough with no next device. The order
    still matches model_init.py, so the rule stands on conformance to the
    reference, not on a defect it was thought to prevent.
    """
    h = ExllamaLoader(build_load_plan("D7a", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load("D7a", 40960)
    assert h["model"].loaded and h["model"].caches, "caches must attach before load"
    assert h["draft_model"].loaded


def test_load_states_use_per_device_rather_than_omitting_it(tmp_path):
    h = ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path).load("B1", 40960)
    assert "use_per_device" in h["model"].load_kwargs
    assert "use_per_device" in h["draft_model"].load_kwargs


def test_a_split_too_small_for_model_plus_cache_is_refused(tmp_path):
    plan = build_load_plan("B1", context_size=40960, max_tokens=128)
    ld = ExllamaLoader(plan, api=_Api(), target_dir=tmp_path, use_per_device=[1.0])
    with pytest.raises(LoadContractViolation) as e:
        ld.load("B1", 40960)
    assert "Insufficient VRAM in split" in str(e.value)


def test_a_sufficient_explicit_split_is_accepted(tmp_path):
    ld = ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                       api=_Api(), target_dir=tmp_path, use_per_device=[23.0])
    assert ld.load("B1", 40960)["model"].loaded


def test_no_cache_is_ever_constructed_without_a_layer_type(tmp_path):
    """The fake refuses layer_type=None because the real Cache would default to fp16."""
    for lane in ("B1", "B2", "C1", "D7a", "C3"):
        h = ExllamaLoader(build_load_plan(lane, context_size=40960, max_tokens=128),
                          api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load(lane, 40960)
        assert h["cache"].layer_type is not None
        assert h["draft_cache"].layer_type is not None


def test_the_generator_is_never_built_on_an_unloaded_model(tmp_path):
    h = ExllamaLoader(build_load_plan("C1", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path).load("C1", 40960)
    assert h["generator"].kw["model"].loaded is True


# ---------------- the MEASURED cache-construction contract ----------------

def test_every_cache_states_max_batch_size_of_one(tmp_path):
    """D6: max_batch_size=16 OOMed, =1 passed. It is stated, never inherited."""
    from tools.bakeoff.exllama_loader import MAX_BATCH_SIZE
    assert MAX_BATCH_SIZE == 1
    for lane in ("B1", "B2", "C1", "D7a", "C3"):
        h = ExllamaLoader(build_load_plan(lane, context_size=40960, max_tokens=128),
                          api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load(lane, 40960)
        assert h["cache"].max_batch_size == 1, lane
        assert h["draft_cache"].max_batch_size == 1, lane


def test_max_history_comes_from_the_actual_drafter_not_a_constant(tmp_path):
    """MTP and DFlash2 are different drafters and may report different sizes."""
    mtp = ExllamaLoader(build_load_plan("C1", context_size=40960, max_tokens=128),
                        api=_Api(), target_dir=tmp_path).load("C1", 40960)
    dfl = ExllamaLoader(build_load_plan("D7a", context_size=40960, max_tokens=128),
                        api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load("D7a", 40960)
    assert mtp["max_history"] == 4 and mtp["max_history_source"] == "drafter_caps"
    assert dfl["max_history"] == 7 and dfl["max_history_source"] == "drafter_caps"
    assert mtp["max_history"] != dfl["max_history"], "not a global constant"
    assert mtp["cache"].max_history == 4 and dfl["cache"].max_history == 7


def test_both_caches_of_a_lane_share_that_drafters_history(tmp_path):
    h = ExllamaLoader(build_load_plan("D7a", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load("D7a", 40960)
    assert h["cache"].max_history == h["draft_cache"].max_history == 7


def test_a_drafter_reporting_nothing_falls_back_and_says_so():
    class _Bare:
        caps = {}
    n, src = ExllamaLoader.draft_history(_Bare())
    assert (n, src) == (4, "reference_fallback"), "the reference's fallback, labelled"
    assert ExllamaLoader.draft_history(None) == (0, "no_drafter")


def test_omitting_either_multiplying_argument_is_refused(tmp_path):
    """The fake refuses what cost the aborted windows: a half-stated cache."""
    api = _Api()
    for missing in ("max_batch_size", "max_history"):
        class _Half(_Cache):
            def __init__(self, model, **kw):
                kw.pop(missing, None)
                super().__init__(model, **kw)
        api.Cache = _Half
        with pytest.raises(LoadContractViolation) as e:
            ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                          api=api, target_dir=tmp_path).load("B1", 40960)
        assert missing in str(e.value)


def test_token_containers_are_never_asked_to_be_truthy():
    """`bool(tensor)` raises for >1 element; None-guards must not do it.

    AST-based, not substring: prose describing the landmine is not the
    landmine, and a text scan cannot tell them apart.
    """
    import ast

    tree = ast.parse((ROOT / "tools/bakeoff/exllama_loader.py").read_text())
    suspect = {"ids", "input_ids", "token_ids", "tokens", "output_ids"}
    bad = []
    for node in ast.walk(tree):
        tests = []
        if isinstance(node, (ast.If, ast.IfExp)):
            tests = [node.test]
        elif isinstance(node, ast.BoolOp):
            tests = list(node.values)
        for t in tests:
            if isinstance(t, ast.Name) and t.id in suspect:
                bad.append((t.id, getattr(t, "lineno", "?")))
            if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) \
                    and t.value.id in suspect:
                bad.append((f"{t.value.id}[...]", getattr(t, "lineno", "?")))
    assert not bad, f"token container used as a truth value: {bad}"


def test_counting_works_on_tensors_and_lists_alike():
    from tools.bakeoff.exllama_loader import _count
    assert _count(torch.ones((1, 17), dtype=torch.long)) == 17
    assert _count(torch.zeros(5, dtype=torch.long)) == 5
    assert _count([1, 2, 3]) == 3
    assert _count(None) == 0


# ---------------- greedy is mandatory, never optional ----------------

def test_the_root_fake_has_no_greedy_attribute_just_like_the_real_one():
    """The old fake invented Sampler.Greedy and hid the production branch."""
    assert hasattr(_Api(), "Sampler")
    assert not hasattr(_Api().Sampler, "Greedy")


def test_every_job_receives_an_explicit_greedy_sampler(tmp_path):
    b, _ = _backend(tmp_path)
    b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
               clock=FakeClock())
    job = b.last_job
    assert "sampler" in job and isinstance(job["sampler"], _FakeGreedy)
    assert job["seed"] == L.SEED, "the frozen seed is recorded on every job"


def test_a_missing_sampler_factory_fails_the_lane_rather_than_omitting_it(tmp_path):
    from tools.bakeoff.exllama_loader import ExllamaBackend, SamplerUnavailable
    api = _Api()
    ld = ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                       api=api, target_dir=tmp_path)
    with pytest.raises(SamplerUnavailable):
        ExllamaBackend(ld.load("B1", 40960), plan=ld.plan, api=api, sampler_factory=None,
                       stop_token_ids=(248046, 248044))


def test_a_sampler_that_will_not_construct_fails_loudly_at_backend_build(tmp_path):
    from tools.bakeoff.exllama_loader import SamplerUnavailable

    def boom():
        raise ImportError("no such sampler in this build")
    with pytest.raises(SamplerUnavailable) as e:
        _backend(tmp_path, sampler_factory=boom)
    assert "will not construct" in str(e.value)


def test_the_real_resolver_names_the_real_path_and_never_falls_back():
    """AST over the resolver body — its docstring explains the old getattr bug,
    and prose describing a landmine is not the landmine."""
    import ast, inspect
    from tools.bakeoff.exllama_loader import resolve_greedy_sampler

    fn = ast.parse(inspect.getsource(resolve_greedy_sampler).lstrip()).body[0]
    imports = [n for n in ast.walk(fn) if isinstance(n, ast.ImportFrom)]
    assert any(n.module == "exllamav3.generator.sampler"
               and any(a.name == "GreedySampler" for a in n.names) for n in imports)
    calls = {getattr(n.func, "attr", getattr(n.func, "id", ""))
             for n in ast.walk(fn) if isinstance(n, ast.Call)}
    assert "getattr" not in calls, "an explicit import, not a capability lookup"
    for n in ast.walk(fn):
        if isinstance(n, ast.Return):
            assert not (isinstance(n.value, ast.Constant) and n.value.value is None), \
                "there is no legal no-sampler path"


def test_no_job_is_ever_constructed_without_a_sampler_argument():
    """AST invariant over the harness: sampler= is not optional anywhere."""
    import ast
    for name in ("exllama_loader.py", "backends.py", "run.py", "bench.py"):
        tree = ast.parse((ROOT / "tools/bakeoff" / name).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                label = getattr(fn, "attr", getattr(fn, "id", ""))
                if label == "Job":
                    kws = {k.arg for k in node.keywords}
                    assert "sampler" in kws, f"{name}: Job() without sampler="


def test_generation_returns_the_actual_token_id_sequence(tmp_path):
    """Determinism must be checkable on IDs; decoded text can hide a difference."""
    b, _ = _backend(tmp_path)
    r = b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock())
    assert r["token_ids"] == [0, 0, 0, 0], "1 + 1 + 2 ids, flattened, as ints"
    assert len(r["token_ids"]) == r["completion_tokens"]


# ---------------- the canonical prompt must survive tokenisation ----------------

def test_tokenisation_flags_are_measured_values_not_defaults():
    from tools.bakeoff.exllama_loader import ADD_BOS, ENCODE_SPECIAL_TOKENS
    assert ADD_BOS is False, "measured against the production tokenizer, not chosen"
    assert ENCODE_SPECIAL_TOKENS is True, "required by 1.4.6, no-op for 1.4.2"


def test_both_tokenisation_flags_are_passed_on_every_encode(tmp_path):
    seen = {}
    b, _ = _backend(tmp_path)
    b.tokenizer.encode = lambda t, **kw: (seen.update(kw),
                                          torch.ones((1, 3), dtype=torch.long))[1]
    b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
               clock=FakeClock())
    assert seen == {"add_bos": False, "encode_special_tokens": True}


def test_a_lane_that_tokenises_the_canonical_prompt_differently_is_refused(tmp_path):
    from tools.bakeoff.exllama_loader import PromptMismatch
    b, _ = _backend(tmp_path)
    b.tokenizer.encode = lambda t, **kw: torch.tensor([[9, 9, 9, 9]])
    with pytest.raises(PromptMismatch) as e:
        b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock(), expected_token_ids=[1, 2, 3])
    assert "canonical prompt" in str(e.value)


def test_matching_token_ids_pass_through_untouched(tmp_path):
    b, _ = _backend(tmp_path)
    b.tokenizer.encode = lambda t, **kw: torch.tensor([[5, 6, 7]])
    r = b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock(), expected_token_ids=[5, 6, 7])
    assert r["completion_tokens"] == 4


def test_no_expectation_supplied_still_generates(tmp_path):
    b, _ = _backend(tmp_path)
    assert b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                      clock=FakeClock())["completion_tokens"] == 4


# ---------------- stop conditions are mandatory, never a default ----------------

def test_the_frozen_stop_set_comes_from_the_artifact_not_from_token_names():
    from tools.bakeoff.exllama_loader import (FROZEN_STOP_TOKEN_IDS,
                                              production_stop_token_ids)
    declared = production_stop_token_ids(L.TARGET)
    assert set(declared) == set(FROZEN_STOP_TOKEN_IDS) == {248046, 248044}


def test_a_missing_generation_config_refuses_rather_than_guessing(tmp_path):
    from tools.bakeoff.exllama_loader import production_stop_token_ids
    (tmp_path / "generation_config.json").write_text('{"bos_token_id": 1}')
    with pytest.raises(Exception) as e:
        production_stop_token_ids(tmp_path)
    assert "refusing to guess" in str(e.value)


def test_every_job_carries_explicit_stop_conditions(tmp_path):
    b, _ = _backend(tmp_path)
    b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
               clock=FakeClock())
    assert b.last_job["stop_conditions"] == [248046, 248044]


def test_a_backend_without_stop_conditions_is_refused(tmp_path):
    from tools.bakeoff.exllama_loader import (ExllamaBackend, StopConditionsMissing,
                                              build_load_plan)
    api = _Api()
    ld = ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                       api=api, target_dir=tmp_path)
    with pytest.raises(StopConditionsMissing):
        ExllamaBackend(ld.load("B1", 40960), plan=ld.plan, api=api,
                       sampler_factory=_FakeGreedy, stop_token_ids=())


def test_termination_evidence_is_recorded_structurally(tmp_path):
    """WHY it stopped and on which token — not inferred from the text."""
    b, _ = _backend(tmp_path)
    r = b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock())
    assert r["eos_reason"] == "stop_token"
    assert r["stop_token_id"] == 248046
    assert r["hit_token_cap"] is False


def test_hitting_the_cap_is_reported_as_such(tmp_path):
    b, _ = _backend(tmp_path)
    b.generator.eos_reason = "max_new_tokens"
    b.generator.stop_token = None
    r = b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock())
    assert r["hit_token_cap"] is True and r["eos_reason"] == "max_new_tokens"


# ---------------- default-parameter audit, asserted ----------------

def test_job_kwargs_match_the_reference_call_site_exactly():
    """The reference passes exactly five. We pass exactly those five.

    Everything else Job offers is accepted at its default BECAUSE the
    reference accepts it — a recorded reason, not an oversight.
    """
    import ast, inspect
    from tools.bakeoff.exllama_loader import ExllamaBackend
    tree = ast.parse(inspect.getsource(ExllamaBackend.generate).lstrip())
    job = next(n for n in ast.walk(tree)
               if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "Job")
    assert {k.arg for k in job.keywords} == {
        "input_ids", "max_new_tokens", "seed", "sampler", "stop_conditions"}


def test_generator_kwargs_match_the_reference_call_site_exactly():
    import ast, inspect
    from tools.bakeoff.exllama_loader import ExllamaLoader
    tree = ast.parse(inspect.getsource(ExllamaLoader.load).lstrip())
    keys = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict):
            keys |= {k.value for k in n.value.keys if isinstance(k, ast.Constant)}
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant):
            keys.add(n.slice.value)
    # the generator receives exactly model/cache/tokenizer (+draft pair)
    assert {"model", "cache", "tokenizer", "draft_model", "draft_cache"} <= keys
    assert "num_draft_tokens" not in keys, (
        "the reference derives it from the drafter's caps, and it must match the "
        "max_history sized from those same caps")


def test_max_history_and_num_draft_tokens_share_one_source(tmp_path):
    """The reference comment warns these must agree; both read default_draft_size."""
    h = ExllamaLoader(build_load_plan("D7a", context_size=40960, max_tokens=128),
                      api=_Api(), target_dir=tmp_path, draft_dir=tmp_path).load("D7a", 40960)
    assert h["max_history"] == h["draft_model"].caps["default_draft_size"]
    assert h["max_history_source"] == "drafter_caps"
