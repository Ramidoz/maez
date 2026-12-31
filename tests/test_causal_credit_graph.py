"""Offline synthetic event times only. No store, daemon, model or delivery surface."""

from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
import subprocess
import sys
from time import perf_counter_ns

import pytest


def timeline(seed, start, n, *, coupled=True):
    """Exactly 85% respond. Independent traffic includes indistinguishable impulses."""
    from core.plastic.causal_credit_graph import ActionSpan, EffectObservation

    rng = Random(seed)
    responsive = set(rng.sample(range(n), 17 * n // 20)) if coupled else set()
    actions, labelled = [], []
    t = start
    for i in range(n):
        t += rng.randrange(210, 481)
        root = f"{seed}-{i}"
        actions.append(ActionSpan("workshop_compile", t, t + 4, root))
        if i in responsive:
            labelled.append((EffectObservation("thermal_impulse", t + 12, delta=2.5), root))
    stop = t + 300
    for name in ("external_load", "thermal_impulse"):
        for _ in range(n):
            at = start + rng.random() * (stop - start)
            labelled.append((EffectObservation(name, at, delta=2.5), None))
    for at in range(start + 11, stop, 197):
        labelled.append((EffectObservation("cron_spike", at), None))
    return actions, sorted(labelled, key=lambda row: row[0].effect_at_s), stop


@pytest.fixture(scope="module")
def fitted():
    from core.plastic.causal_credit_graph import CausalCreditGraph

    actions, labelled, end = timeline(47, 0, 400)
    effects = [effect for effect, _ in labelled]
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=end)
    return graph, actions, effects, end


def test_strict_rank_against_each_rotated_timeline(fitted):
    graph, actions, effects, end = fitted
    (edge,) = graph.edges
    assert (edge.source_type, edge.effect_type, edge.lag_bin) == (
        "workshop_compile",
        "thermal_impulse",
        (8, 30),
    )
    # Independent brute-force reference. Rotate the whole train, never the real join.
    times = [e.effect_at_s for e in effects if e.effect_type == edge.effect_type]
    assert sum(t == a.start_s + 12 for t in times for a in actions) == 340
    counts = []
    for i in range(20):
        rotated = [(t + i * end / 20) % end for t in times]
        counts.append(sum(any(8 <= t - a.start_s < 30 for t in rotated) for a in actions))
    assert edge.trials == 400
    assert edge.support == counts[0]
    assert edge.placebo_hits == tuple(counts[1:])
    assert edge.support > max(edge.placebo_hits)
    assert edge.p_value == 0.05
    assert edge.p_effect == counts[0] / 400
    assert edge.p_baseline == sum(counts[1:]) / (19 * 400)
    assert edge.peak_s == 12
    assert edge.lift > 1
    print(
        f"support={edge.support}/{edge.trials} controls={edge.placebo_hits} "
        f"lift={edge.lift:.5f} p={edge.p_value}"
    )


@pytest.mark.parametrize("seed", [71, 8802926])
def test_held_out_root_accuracy_and_probability_calibration(fitted, seed):
    graph, _, _, start = fitted
    actions, labelled, _ = timeline(seed, start, 200)
    tp = fp = tn = fn = 0
    scores = []
    for effect, truth in labelled:
        recent = [a for a in actions if 0 <= effect.effect_at_s - a.start_s < 3600]
        result = graph.attribute_effect(effect, recent)
        assert result.provenance == "attributed"
        assert 0 <= result.p_reafferent <= 1
        assert result.p_exafferent == 1 - result.p_reafferent
        if result.p_reafferent >= 0.5:
            scores.append(result.p_reafferent)
            cause = result.candidates[0]
            assert cause.path == ("workshop_compile", "thermal_impulse")
            assert cause.score == result.p_reafferent
            if truth is not None:
                assert cause.execution_root_id == truth
                assert cause.lags_s == (12,)
                tp += 1
            else:
                assert effect.effect_type == "thermal_impulse"
                fp += 1
        else:
            if result.candidates:
                assert result.status == "exafferent" and effect.effect_type == "thermal_impulse"
            else:
                assert result.status == "exafferent_unexplained" and result.p_reafferent == 0
            if truth is None:
                tn += 1
            else:
                fn += 1
    accuracy = (tp + tn) / len(labelled)
    precision = tp / len(scores)
    predicted = sum(scores) / len(scores)
    print(
        f"seed={seed} holdout={tp + tn}/{len(labelled)} accuracy={accuracy:.6f} "
        f"TP={tp} TN={tn} FP={fp} FN={fn} predicted={predicted:.6f} precision={precision:.6f}"
    )
    assert tp == 170
    assert accuracy >= 0.95
    assert (tp + 200 - fp) / 370 >= 0.95  # same-label events alone
    assert abs(predicted - precision) < 0.04


def test_pure_exafference_no_false_edges():
    from core.plastic.causal_credit_graph import CausalCreditGraph

    for seed in range(10):
        actions, events, stop = timeline(seed, 1000, 200, coupled=False)
        graph = CausalCreditGraph.fit(actions, (e for e, _ in events), start_s=1000, end_s=stop)
        assert not graph.edges, (seed, graph.edges)
    print("noise-only admissions=0 (10 timelines x 3 targets x 6 bins, 180 nominal candidates)")


def test_one_tied_rotation_vetoes_a_high_lift_periodic_coincidence():
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    rng = Random(19)
    first = [200 * i + rng.randrange(90) for i in range(40)]
    starts = first + [t + 10000 for t in first]
    actions = [ActionSpan("a", t, t, str(t)) for t in starts]
    effects = [EffectObservation("b", t + 12) for t in starts]
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=20000)
    assert not graph.edges  # rotation 10 of 19 reproduces the exact observed train


@pytest.mark.parametrize("phase", [1, 0.1])
def test_phase_locked_clock_is_not_identifiable_even_on_a_partial_period(phase):
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    starts = range(0, 19900, 197)
    actions = [ActionSpan("a", t, t, str(t)) for t in starts]
    effects = [EffectObservation("b", t + phase) for t in starts]
    assert not CausalCreditGraph.fit(actions, effects, start_s=0, end_s=20000).edges


def test_a_replicated_peak_distinguishes_other_lags_in_the_same_bin(fitted):
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    graph, _, _, end = fitted
    restored = CausalCreditGraph.load_state(graph.save_state())
    root = ActionSpan("workshop_compile", end, end + 1, "root")
    for model in (graph, restored):
        near = EffectObservation("thermal_impulse", end + 12)
        far = EffectObservation("thermal_impulse", end + 22)
        assert model.attribute_effect(near, [root]).p_reafferent > 0.95
        assert model.attribute_effect(far, [root]).p_reafferent < 0.5
        other = replace(root, start_s=end + 10, end_s=end + 11, execution_root_id="other")
        assert model.attribute_effect(far, [root, other]).candidates[0].execution_root_id == "other"


def test_same_label_holdout_at_common_one_second_resolution(fitted):
    """Independent replay. Remove subsecond information from all background impulses."""
    graph, _, _, end = fitted
    actions, events, _ = timeline(20260910, end, 400)
    mistakes = 0
    count = 0
    for e, truth in events:
        if e.effect_type == "thermal_impulse":
            event = replace(e, effect_at_s=int(e.effect_at_s))
            result = graph.attribute_effect(event, actions)
            mistakes += (result.p_reafferent >= 0.5) != (truth is not None)
            count += 1
    print(f"whole-second same-label holdout={count - mistakes}/{count}")
    assert count == 740 and mistakes / count < 0.01


def test_two_modes_for_anonymous_slot_and_ranked_alternatives():
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    rng = Random(13)
    times = [1500 * i + rng.randrange(800) for i in range(100)]
    actions = [ActionSpan(0, t, t + 6, str(t)) for t in times]
    effects = [EffectObservation("change", t + (0 if i % 3 else 70)) for i, t in enumerate(times)]
    effects.extend(EffectObservation("change", rng.uniform(0, 150000)) for _ in range(80))
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=150000)
    assert {e.lag_bin for e in graph.edges} == {(0, 2), (30, 120)}
    new = [ActionSpan(0, t, t + 6, str(t)) for t in (150000, 150070)]
    result = graph.attribute_effect(EffectObservation("change", 150070), new)
    fast, slow = result.candidates
    assert fast.lags_s == (0,) and slow.lags_s == (70,)
    assert result.p_reafferent == fast.score > slow.score


def test_support_needs_distinct_roots_and_nonoverlapping_complete_windows():
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    roots = [ActionSpan("a", i / 100, 1, str(i)) for i in range(100)]
    pulse = EffectObservation("b", 12)
    assert not CausalCreditGraph.fit(roots * 2, [pulse] * 20, start_s=0, end_s=500).edges
    with pytest.raises(ValueError):
        CausalCreditGraph.fit([roots[0], replace(roots[0], end_s=2)], [], start_s=0, end_s=5)
    rng = Random(98)
    times = [i * 100 + rng.randrange(60) for i in range(20)] + [2490]
    actions = [ActionSpan("a", t, t, str(t)) for t in times]
    effects = [EffectObservation("b", t + 8) for t in times]
    graph = CausalCreditGraph.fit(actions * 2, effects, start_s=0, end_s=2500)
    (edge,) = graph.edges
    assert edge.trials == edge.support == 20  # the last window was cut short
    assert not CausalCreditGraph.fit(
        actions * 2, effects, start_s=0, end_s=2500, min_support=21
    ).edges


def test_never_wrap_or_use_future_actions_or_training_outcomes(fitted):
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    graph, _, _, end = fitted
    span = ActionSpan("workshop_compile", end + 20, end + 50, "new")
    for lag in (-12, 0, 7.99, 8, 29.99, 30, 3600):
        effect = EffectObservation("thermal_impulse", span.start_s + lag)
        result = graph.attribute_effect(effect, [span, span])
        assert len(result.candidates) == int(8 <= lag < 30)
    with pytest.raises(ValueError):
        graph.attribute_effect(EffectObservation("thermal_impulse", end - 1), [])
    with pytest.raises(ValueError):
        CausalCreditGraph.fit([], [EffectObservation("x", 10)], start_s=0, end_s=10)
    rng = Random(201)
    starts = [i * 6000 + rng.randrange(100, 1800) for i in range(50)]
    actions = [ActionSpan("x", t, t, str(t)) for t in starts]
    before = [EffectObservation("y", t - 1) for t in starts]
    assert not CausalCreditGraph.fit(actions, before, start_s=0, end_s=300000).edges


def test_two_hops_need_an_actual_intermediate_and_cannot_cycle():
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    rng = Random(904)
    times = [i * 18000 + rng.randrange(9000) for i in range(80)]
    actions = [ActionSpan("action_a", t, t + 1, str(i)) for i, t in enumerate(times)]
    effects = [
        EffectObservation(name, t + lag)
        for t in times
        for name, lag in (
            ("intermediate_b", 450),
            ("outcome_c", 3650),
            ("action_a", 490),
            ("third", 6800),
        )
    ]
    end = 80 * 18000
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=end)
    graph = CausalCreditGraph.load_state(graph.save_state())
    first, second = sorted(graph.edges, key=lambda edge: edge.lag_bin)
    assert first.lag_bin == (120, 600) and second.lag_bin == (600, 3600)
    for edge in (first, second):
        assert edge.p_value == 0.05 and len(edge.placebo_hits) == 19
        assert edge.support == 80 and edge.support > max(edge.placebo_hits)
    root = ActionSpan("action_a", end, end + 1, "root")
    middle = EffectObservation("intermediate_b", end + 450)
    outcome = EffectObservation("outcome_c", end + 3650)
    assert not graph.attribute_effect(outcome, [root]).candidates
    assert not graph.attribute_effect(
        outcome, [root], recent_effects=[replace(middle, effect_at_s=end + 3700)]
    ).candidates
    # The first onset misses the learned peak. A later pulse
    # cannot replace it just because its lag fits the final observation.
    early = replace(middle, effect_at_s=end + 130)
    assert not graph.attribute_effect(outcome, [root], recent_effects=[middle, early]).candidates
    result = graph.attribute_effect(outcome, [root], recent_effects=[middle])
    (cause,) = result.candidates
    assert cause.path == ("action_a", "intermediate_b", "outcome_c")
    assert cause.lags_s == (450, 3200)
    assert cause.execution_root_id == "root"
    assert cause.score == 0.75 * (first.score(450) * second.score(3200))
    assert result.p_reafferent == cause.score
    cycle = EffectObservation("action_a", end + 490)
    assert not graph.attribute_effect(cycle, [root], recent_effects=[middle]).candidates
    third = EffectObservation("third", end + 6800)
    assert not graph.attribute_effect(third, [root], recent_effects=[middle, outcome]).candidates
    print(f"chain={cause.path} lags_s={cause.lags_s} score={cause.score:.6f}")


def test_simultaneous_effects_do_not_imply_an_ordered_chain():
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    rng = Random(311)
    starts = [500 * i + rng.randrange(300) for i in range(80)]
    actions = [ActionSpan("a", t, t, str(i)) for i, t in enumerate(starts)]
    # D follows by half a second, so an exact tie falls in the same
    # learned second. Only the order check can reject the spurious hop.
    effects = [
        EffectObservation(name, t + lag)
        for t in starts
        for name, lag in (("b", 4), ("c", 4), ("d", 4.5))
    ]
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=40000)
    assert {(e.source_type, e.effect_type) for e in graph.edges if e.parent is not None} == {
        ("b", "d"),
        ("c", "d"),
    }
    same = EffectObservation("b", 40004)
    query = EffectObservation("d", 40004)
    root = ActionSpan("a", 40000, 40000, "query")
    result = graph.attribute_effect(query, [root], recent_effects=[same])
    assert [c.path for c in result.candidates] == [("a", "d")]


def test_ranked_hypotheses_do_not_multiply_duplicate_evidence(fitted):
    from core.plastic.causal_credit_graph import ActionSpan, EffectObservation

    graph, _, _, end = fitted
    outcome = EffectObservation("thermal_impulse", end + 25)
    a = ActionSpan("workshop_compile", end + 1, end + 2, "a")
    b = replace(a, start_s=end + 12, end_s=end + 13, execution_root_id="b")
    both = graph.attribute_effect(outcome, [b, a, b])
    assert both == graph.attribute_effect(outcome, [a, b])
    assert {c.execution_root_id for c in both.candidates} == {"a", "b"}
    assert both.p_reafferent == graph.attribute_effect(outcome, [a]).p_reafferent


def test_canonical_state_and_tamper_detection(fitted):
    from core.plastic.causal_credit_graph import CausalCreditGraph

    graph, actions, effects, end = fitted
    data = graph.save_state()
    assert sha256(data[:-32]).digest() == data[-32:]
    assert CausalCreditGraph.load_state(data).save_state() == data
    print(f"stable checkpoint={len(data)} bytes sha256={data[-32:].hex()}")
    assert (
        CausalCreditGraph.fit(
            reversed(actions), reversed(effects), start_s=0, end_s=end
        ).save_state()
        == data
    )
    for blob in (data[:-1], data + b" ", data[1:]):
        with pytest.raises(ValueError):
            CausalCreditGraph.load_state(blob)
    for damage in ("support", "tie", "parent", "duplicate"):
        packet = json.loads(data[:-32])
        edge = packet["edges"][0]
        if damage == "support":
            edge["support"] = 0
        elif damage == "tie":
            edge["placebo_hits"][0] = edge["support"]
        elif damage == "parent":
            edge["parent"] = 0
        else:
            packet["edges"].append(edge)
        forged = json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()
        with pytest.raises(ValueError):
            CausalCreditGraph.load_state(forged + sha256(forged).digest())


def test_reject_invalid_observations():
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    for bad in (True, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            ActionSpan("a", bad, 10, "root")
        with pytest.raises(ValueError):
            EffectObservation("b", bad)
    with pytest.raises(ValueError):
        EffectObservation("b", 0, delta=float("nan"))
    with pytest.raises(ValueError):
        ActionSpan("a", 3, 2, "root")
    with pytest.raises(ValueError):
        ActionSpan("a", 1, 2, " ")
    with pytest.raises(ValueError):
        CausalCreditGraph.fit([], [], start_s=10, end_s=10)
    with pytest.raises(ValueError):
        CausalCreditGraph.fit([], [], start_s=0, end_s=50, min_support=0)


def test_attribution_p95(fitted):
    from core.plastic.causal_credit_graph import ActionSpan, EffectObservation

    graph, _, _, end = fitted
    actions = [
        ActionSpan("workshop_compile", end + 30 * i, end + 30 * i + 3, str(i)) for i in range(120)
    ]
    effect = EffectObservation("thermal_impulse", actions[-1].start_s + 12)
    samples = []
    for _ in range(2000):
        t = perf_counter_ns()
        result = graph.attribute_effect(effect, actions)
        samples.append(perf_counter_ns() - t)
        assert result.candidates[0].execution_root_id == "119"
    p95 = sorted(samples)[1899]
    print(f"attribution p95={p95} ns (2000 calls, 120 spans)")
    assert p95 < 1_000_000


def test_isolated_import():
    """Both parent and child run via serial, CPU-pinned pytest."""
    if os.environ.get("CAUSAL_GRAPH_IMPORT_CHILD") != "1":
        env = dict(
            os.environ,
            CAUSAL_GRAPH_IMPORT_CHILD="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
            PYTHONPATH="",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            LD_LIBRARY_PATH="/home/rohit/maez/vendor/sqlite/lib",
        )
        run = subprocess.run(
            [
                "taskset",
                "-c",
                "0-3,10-31",
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-s",
                "-p",
                "no:cacheprovider",
                f"{__file__}::test_isolated_import",
            ],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        assert run.returncode == 0, run.stdout + run.stderr
        assert "1 passed" in run.stdout and "zero forbidden imports" in run.stdout
        return

    forbidden = {
        "torch",
        "cuda",
        "cupy",
        "nvidia",
        "transformers",
        "llama_cpp",
        "ollama",
        "openai",
        "anthropic",
        "vllm",
        "litellm",
        "llm",
        "core.llm",
        "core.brain",
        "core.llm_client",
        "core.routing.llm_client",
        "core.plastic.bridge",
    }
    attempted = []

    class BlockModels:
        def find_spec(self, fullname, path, target=None):
            if fullname in forbidden:
                attempted.append(fullname)
                raise AssertionError(fullname)

    guard = BlockModels()
    sys.meta_path.insert(0, guard)
    try:
        from core.plastic import causal_credit_graph as ccg

        assert Path(ccg.__file__).resolve() == (
            Path(__file__).resolve().parents[1] / "core/plastic/causal_credit_graph.py"
        )
        actions, events, stop = timeline(4, 0, 40)
        graph = ccg.CausalCreditGraph.fit(actions, (e for e, _ in events), start_s=0, end_s=stop)
        restored = graph.load_state(graph.save_state())
        query = ccg.EffectObservation("thermal_impulse", stop + 12)
        assert restored.attribute_effect(
            query, [replace(actions[0], start_s=stop, end_s=stop)]
        ).candidates
        assert not attempted and forbidden.isdisjoint(sys.modules)
        print("zero forbidden imports")
    finally:
        sys.meta_path.remove(guard)
