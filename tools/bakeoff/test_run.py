# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""run.py is a thin executor. It may not invent lane settings or policy.

Every value it uses comes from fcff466 via lanes.py. These tests exist to
catch the day someone adds a knob here instead of amending the protocol.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.bakeoff import lanes as L
from tools.bakeoff.bench import STATUS_FAILED, STATUS_PARTIAL, BenchTimeout, FakeClock
from tools.bakeoff.run import (
    RESULTS_ROOT,
    AbortRun,
    LaneSession,
    build_spec,
    interpreter_for,
    main,
    require_draft,
    require_nvfp4,
    resolve_lane,
    results_path,
)

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ("bench.py", "backends.py", "lanes.py", "run.py")


# ---------------- lane name resolves to the frozen config ----------------

def test_lane_name_resolves_to_the_frozen_config_object():
    for name in L.LANES:
        assert resolve_lane(name) == L.LANES[name], "run.py must not shadow lanes.py"


def test_an_unknown_lane_is_refused():
    with pytest.raises(KeyError):
        resolve_lane("D9")


def test_run_introduces_no_settings_of_its_own():
    src = (ROOT / "tools/bakeoff/run.py").read_text()
    for invented in ("warmups =", "measured =", "seed =", "SEED =", "WARMUPS =",
                     "MEASURED =", "CONTEXT_SIZES =", "OUTPUT_LIMITS ="):
        assert invented not in src, f"run.py defines {invented!r}; it must come from lanes.py"


# ---------------- protocol validation ----------------

def test_requested_context_and_output_must_be_frozen_values():
    for ctx, out in ((50000, 128), (40960, 999), (0, 128)):
        with pytest.raises(ValueError):
            build_spec("B1", context_size=ctx, max_tokens=out,
                       env_sha256="e", model_sha256="m")


def test_a_frozen_request_builds_the_protocol_spec():
    s = build_spec("D7a", context_size=81920, max_tokens=512,
                   env_sha256="e" * 64, model_sha256="m" * 64)
    assert (s.seed, s.warmups, s.measured) == (L.SEED, L.WARMUPS, L.MEASURED)
    assert s.context_size == 81920 and s.max_tokens == 512
    assert s.ttft_is_end_to_end is False


def test_only_lane_a_carries_end_to_end_ttft():
    a = build_spec("A", context_size=40960, max_tokens=128, env_sha256="e", model_sha256="m")
    b = build_spec("B2", context_size=40960, max_tokens=128, env_sha256="e", model_sha256="m")
    assert a.ttft_is_end_to_end is True and b.ttft_is_end_to_end is False


# ---------------- interpreter / backend selection ----------------

def test_each_lane_names_its_own_interpreter():
    assert interpreter_for("A") is None, "lane A is HTTP; it needs no venv"
    assert interpreter_for("B1").endswith("venv_b1/bin/python")
    assert interpreter_for("B2").endswith("venv_b/bin/python")
    for lane in ("C1", "C2", "C3"):
        assert interpreter_for(lane).endswith("venv_c/bin/python")


def test_c1_c2_c3_share_one_interpreter_so_the_build_is_not_a_variable():
    assert interpreter_for("C1") == interpreter_for("C2") == interpreter_for("C3")


def test_b1_and_b2_use_different_interpreters_because_versions_differ():
    assert interpreter_for("B1") != interpreter_for("B2")


# ---------------- C2 draft / C3 nvfp4 requirements ----------------

def test_c2_requires_the_frozen_dflash2_draft():
    assert require_draft("D7a") == L.DRAFT
    with pytest.raises(AbortRun):
        require_draft("C1")


def test_c2_draft_path_is_the_frozen_one_not_an_argument():
    assert require_draft("D7a").endswith("Qwen3.8-27B-DFlash2-EXL3-5.0bpw")
    assert require_draft("C3") == L.DRAFT


def test_c3_requires_the_frozen_nvfp4_cache_setting():
    assert require_nvfp4("C3") == "nvfp4"
    for lane in ("C1", "C2", "B1"):
        with pytest.raises(AbortRun):
            require_nvfp4(lane)


# ---------------- process lifecycle and clean unload ----------------

class _Loader:
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    def load(self, lane, ctx):
        if self.fail:
            raise RuntimeError("load failed")
        self.events.append(("load", lane, ctx))
        return {"backend": object()}

    def unload(self, handle):
        self.events.append(("unload",))


def test_a_session_loads_then_unloads_exactly_once():
    ld = _Loader()
    with LaneSession("B1", 40960, loader=ld):
        pass
    assert ld.events == [("load", "B1", 40960), ("unload",)]


def test_a_session_unloads_even_when_the_body_raises():
    ld = _Loader()
    with pytest.raises(RuntimeError):
        with LaneSession("C1", 40960, loader=ld):
            raise RuntimeError("boom mid-lane")
    assert ("unload",) in ld.events, "VRAM must be released even on failure"


def test_a_failed_load_aborts_and_does_not_leave_a_dangling_unload():
    ld = _Loader(fail=True)
    with pytest.raises(AbortRun):
        with LaneSession("C2", 40960, loader=ld):
            pass
    assert ld.events == []


# ---------------- cold-context semantics ----------------

def test_one_process_may_run_exactly_one_context_size(tmp_path):
    with pytest.raises(ValueError):
        main(["--lane", "B1", "--ctx", "40960", "--ctx", "81920", "--out", "128"], runner=lambda **kw: {}, results_root=tmp_path)


def test_the_cli_refuses_to_reuse_a_process_across_contexts():
    from tools.bakeoff.run import COLD_CONTEXT_NOTE
    assert "cold" in COLD_CONTEXT_NOTE.lower()
    src = (ROOT / "tools/bakeoff/run.py").read_text()
    assert "for ctx in" not in src, "iterating contexts in-process would warm the cache"


# ---------------- timeout / abort propagation ----------------

def test_a_timeout_inside_a_lane_propagates_as_abort_not_silence(tmp_path):
    def runner(**kw):
        raise BenchTimeout("lane exceeded deadline")
    with pytest.raises(AbortRun):
        main(["--lane", "B1", "--ctx", "40960", "--out", "128"], runner=runner, results_root=tmp_path)


def test_an_abort_still_writes_whatever_was_gathered(tmp_path):
    out = tmp_path / "results.jsonl"
    partial = {"lane": "B1", "status": STATUS_PARTIAL, "measured_ok": 4, "samples": [{}]}
    def runner(**kw):
        raise AbortRun("gpu fault", partial=partial)
    with pytest.raises(AbortRun):
        main(["--lane", "B1", "--ctx", "40960", "--out", "128", "--results", str(out)], runner=runner, results_root=tmp_path)
    rows = [json.loads(l) for l in out.read_text().splitlines()]
    assert rows and rows[0]["status"] == STATUS_PARTIAL
    assert rows[0]["aborted"] is True


def test_a_failed_lane_is_recorded_rather_than_discarded(tmp_path):
    out = tmp_path / "r.jsonl"
    rec = {"lane": "C3", "status": STATUS_FAILED, "measured_ok": 0, "samples": []}
    main(["--lane", "C3", "--ctx", "40960", "--out", "128", "--results", str(out)], runner=lambda **kw: rec, results_root=tmp_path)
    assert json.loads(out.read_text().splitlines()[0])["status"] == STATUS_FAILED


# ---------------- warmups never leak into statistics ----------------

def test_run_never_recomputes_statistics_over_warmups():
    src = (ROOT / "tools/bakeoff/run.py").read_text()
    for leak in ("median(", "quartiles(", "decode_tok_s_median ="):
        assert leak not in src, "statistics belong to bench.run_lane, not to the CLI"


def test_the_cli_passes_the_frozen_warmup_count_through_untouched(tmp_path):
    seen = {}
    main(["--lane", "B1", "--ctx", "40960", "--out", "128"],
         runner=lambda **kw: (seen.update(kw), {"lane": "B1", "status": "complete"})[1],
         results_root=tmp_path)
    assert seen["spec"].warmups == L.WARMUPS and seen["spec"].measured == L.MEASURED


# ---------------- artifacts stay where they belong ----------------

def test_results_default_under_the_bakeoff_results_root():
    assert str(results_path(None)).startswith(str(RESULTS_ROOT))
    assert "local/bakeoff/results" in str(results_path(None))


def test_a_path_outside_the_results_root_is_refused():
    for bad in ("/home/rohit/maez/memory/x.jsonl", "/home/rohit/maez/logs/x.jsonl",
                "/tmp/x.jsonl", "/home/rohit/maez/local/bakeoff/../../logs/x.jsonl"):
        with pytest.raises(ValueError):
            results_path(bad)


def test_a_path_inside_the_results_root_is_accepted(tmp_path):
    ok = RESULTS_ROOT / "lane_b1_40960_128.jsonl"
    assert results_path(str(ok)) == ok


def test_an_injected_root_confines_writes_to_it(tmp_path):
    assert results_path(None, root=tmp_path) == tmp_path / "bakeoff.jsonl"
    with pytest.raises(ValueError):
        results_path("/tmp/elsewhere.jsonl", root=tmp_path)


# ---------------- the harness cannot reach Maez at all ----------------

def test_no_harness_file_references_a_lived_store():
    for name in HARNESS:
        src = (ROOT / "tools/bakeoff" / name).read_text()
        for banned in ("core.memory", "core.cognition", "core.routing", "daemon",
                       "chroma", "occurrence_archive", "candidate_delivery",
                       "speaker_atomic", "root_ancestry", "inference_passes",
                       "memory/db", "ledger", "private_thoughts"):
            assert banned not in src, f"{name} references {banned!r}"


def test_no_harness_file_writes_outside_the_results_root():
    for name in HARNESS:
        src = (ROOT / "tools/bakeoff" / name).read_text()
        assert "/home/rohit/maez/logs" not in src
        assert "/home/rohit/maez/memory" not in src


# ---------------- in-process lanes reach the real loader ----------------

def test_an_in_process_lane_runs_end_to_end_and_the_parity_gate_is_live(tmp_path):
    """The real execute_lane path carries the canonical prompts AND the gate.

    A fake tokenizer cannot reproduce production's token ids, so every
    sample is refused by PromptMismatch — which is the gate proving it is
    active inside the production code path, not merely unit-tested beside
    it. A lane that would answer a different question yields no numbers.
    """
    from tools.bakeoff.bench import STATUS_FAILED
    from tools.bakeoff.exllama_loader import ExllamaLoader, build_load_plan
    from tools.bakeoff.test_exllama_loader import _Api, _FakeGreedy
    from tools.bakeoff.run import execute_lane

    api = _Api()
    loader = ExllamaLoader(build_load_plan("D7a", context_size=40960, max_tokens=128),
                           api=api, target_dir=tmp_path, draft_dir=tmp_path)
    rec = execute_lane(spec=build_spec("D7a", context_size=40960, max_tokens=128,
                                       env_sha256="e", model_sha256="m"),
                       lane="D7a", exllama=loader, sampler_factory=_FakeGreedy)
    assert rec["lane"] == "D7a" and rec["measured_count"] == L.MEASURED
    assert rec["status"] == STATUS_FAILED and rec["measured_ok"] == 0
    assert rec["decode_tok_s_median"] is None
    assert all("PromptMismatch" in s["error"] for s in rec["samples"])
    # LaneSession owns the handle; unload happens on exit regardless of outcome
    # and is asserted directly in the loader suite.


def test_launching_an_in_process_lane_from_the_wrong_interpreter_aborts():
    from tools.bakeoff.run import execute_lane
    with pytest.raises(AbortRun) as e:
        execute_lane(spec=build_spec("B1", context_size=40960, max_tokens=128,
                                     env_sha256="e", model_sha256="m"), lane="B1")
    assert "venv_b1" in str(e.value)


def test_main_refuses_to_run_without_an_explicitly_granted_results_root():
    """Authority to write the evidence sink comes from composition, not from a default."""
    import inspect
    from tools.bakeoff.run import main as _m
    assert inspect.signature(_m).parameters["results_root"].default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        _m(["--lane", "B1", "--ctx", "40960", "--out", "128"], runner=lambda **kw: {})


# ---------------- each transport gets the right prompt form ----------------

def test_the_http_lane_sends_raw_messages_and_the_inproc_lanes_rendered_bytes():
    from tools.bakeoff import canonical
    raw, rendered = canonical.raw_prompts(), canonical.rendered_prompts()
    assert len(raw) == len(rendered) == 3
    for r_, d_ in zip(raw, rendered):
        assert "<|im_start|>" not in r_, "Lane A templates server-side; sending "\
                                         "rendered text would template it twice"
        assert "<|im_start|>" in d_ and r_ in d_


def test_every_rendered_prompt_carries_its_production_token_ids():
    from tools.bakeoff import canonical
    m = canonical.expected_ids_by_prompt()
    assert set(m) == set(canonical.rendered_prompts())
    assert all(isinstance(v, list) and v for v in m.values())


def test_the_backend_parity_checks_without_the_caller_remembering(tmp_path):
    from tools.bakeoff.exllama_loader import (ExllamaLoader, PromptMismatch,
                                              build_load_plan, make_backend)
    from tools.bakeoff.test_exllama_loader import _Api, _FakeGreedy
    api = _Api()
    ld = ExllamaLoader(build_load_plan("B1", context_size=40960, max_tokens=128),
                       api=api, target_dir=tmp_path)
    b = make_backend(ld.load("B1", 40960), plan=ld.plan, api=api,
                     sampler_factory=_FakeGreedy,
                     expected_ids_by_prompt={"p": [1, 2, 3]})
    from tools.bakeoff.bench import FakeClock
    with pytest.raises(PromptMismatch):
        b.generate(prompt="p", max_tokens=128, seed=L.SEED, context_size=40960,
                   clock=FakeClock())
