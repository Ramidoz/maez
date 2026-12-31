"""Offline synthetic event times only. No store, daemon, model or delivery surface."""

from bisect import bisect_left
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


def _full_search(n_shifts=59_999):
    from core.plastic.causal_credit_graph import JoinRuleContract

    # 3 effects x 6 lags, plus every 2-hop continuation. Resolve alpha / 234
    # even with several near-zero shifts in the positive control.
    return JoinRuleContract(rule_id="full.v2", n_shifts=n_shifts)


@pytest.fixture(scope="module")
def fitted():
    from core.plastic.causal_credit_graph import CausalCreditGraph

    actions, labelled, end = timeline(47, 0, 400)
    effects = [effect for effect, _ in labelled]
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=end, contract=_full_search())
    return graph, actions, effects, end


def test_corrected_rank_against_rotated_timelines(fitted):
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
    rng = Random(graph.contract.seed)
    n = graph.contract.n_shifts

    def count(offset):
        rotated = sorted((t + offset) % end for t in times)
        return sum(
            bisect_left(rotated, a.start_s + 8) < bisect_left(rotated, a.start_s + 30)
            for a in actions
        )

    assert edge.trials == 400
    assert edge.support == count(0) == 346
    assert len(edge.placebo_hits) == n
    # Check the default draw count and every tie or stronger draw by brute force.
    for i, hits in enumerate(edge.placebo_hits):
        offset = rng.random() * end
        if i < 199 or hits >= edge.support:
            assert count(offset) == hits
    rank = 1 + sum(h >= edge.support for h in edge.placebo_hits)
    assert edge.p_value == rank / (n + 1) <= graph.contract.alpha / graph.family_size
    assert edge.p_effect == edge.support / 400
    assert edge.p_baseline == sum(edge.placebo_hits) / (n * 400)
    assert graph.family_size == 234
    assert edge.peak_s == 12
    assert edge.lift > 1
    print(
        f"support={edge.support}/{edge.trials} max_control={max(edge.placebo_hits)} "
        f"lift={edge.lift:.5f} p={edge.p_value}"
    )


def test_same_cohort_with_coarser_permutation_resolution_abstains(fitted):
    graph, actions, effects, end = fitted
    shorter = _full_search(5999)
    (edge,) = graph.edges
    rank = 1 + sum(c >= edge.support for c in edge.placebo_hits[: shorter.n_shifts])
    assert rank == 2
    assert rank / (shorter.n_shifts + 1) > shorter.alpha / graph.family_size
    coarse = graph.fit(actions, effects, start_s=0, end_s=end, contract=shorter)
    assert coarse.family_size == graph.family_size and not coarse.edges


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
        graph = CausalCreditGraph.fit(
            actions, (e for e, _ in events), start_s=1000, end_s=stop, contract=_full_search(5999)
        )
        assert not graph.edges, (seed, graph.edges)
    print("noise-only admissions=0 (10 timelines x 3 targets x 6 bins, 180 nominal candidates)")


def test_high_background_effect_survives_graph_wide_correction_without_doubled_lift():
    from core.plastic.causal_credit_graph import ActionSpan, EffectObservation, CausalCreditGraph

    rng = Random(61)
    starts = [200 * i + rng.randrange(150) for i in range(100)]
    actions = [ActionSpan("a", t, t, str(t)) for t in starts]
    # Poisson background with 1 - exp(-0.8) ~= 55% occupancy in two seconds.
    times = [t + rng.uniform(0.1, 1.9) for t in starts[:-1]]
    for _ in range(8000):
        t = rng.random() * 20000
        if not 0 <= t - starts[int(t // 200)] < 2:
            times.append(t)
    effects = [EffectObservation("b", t) for t in times]
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=20000)
    edge = next(e for e in graph.edges if e.lag_bin == (0, 2))
    assert edge.p_effect == 0.99 and edge.p_baseline == pytest.approx(0.55, abs=0.025)
    assert edge.lift < 2 and edge.attributable_fraction > 0
    assert graph.join_rule_version == graph.contract.rule_id
    assert graph.family_size > 1 and edge.p_value <= graph.contract.alpha / graph.family_size
    stricter = replace(graph.contract, min_attributable_fraction=edge.attributable_fraction)
    filtered = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=20000, contract=stricter)
    assert not any(e.lag_bin == (0, 2) for e in filtered.edges)


def test_holm_counts_the_entire_search_including_unsuccessful_bins():
    from core.plastic.causal_credit_graph import (
        ActionSpan,
        EffectObservation,
        CausalCreditGraph,
        JoinRuleContract,
    )

    rng = Random(31)
    starts = [i * 1000 + rng.randrange(500) for i in range(100)]
    actions = [ActionSpan("a", t, t, str(t)) for t in starts]
    effects = [EffectObservation("b", t + 1) for t in starts]
    rule = JoinRuleContract(rule_id="rank.v2", lag_bins=((0, 2),), n_shifts=19)

    def fit(contract):
        return CausalCreditGraph.fit(actions, effects, start_s=0, end_s=100000, contract=contract)

    assert fit(rule).edges[0].p_value == 0.05
    wider = replace(rule, lag_bins=((0, 2), (2, 8)))
    assert not fit(wider).edges
    assert fit(replace(wider, n_shifts=199)).edges
    assert not fit(replace(rule, alpha=0.01)).edges


def test_subsecond_lag_contract_respects_half_open_window_and_replay():
    from core.plastic.causal_credit_graph import (
        ActionSpan,
        EffectObservation,
        CausalCreditGraph,
        JoinRuleContract,
    )

    rng = Random(67)
    starts = [i * 100 + rng.random() * 80 for i in range(100)]
    actions = [ActionSpan("a", t, t, str(t)) for t in starts]
    effects = [EffectObservation("b", t + 0.4) for t in starts]
    rule = JoinRuleContract(lag_bins=((0.25, 0.5),), rule_id="subsecond.v1")
    g = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=10000, contract=rule)
    (edge,) = g.load_state(g.save_state()).edges
    assert edge.peak_s is None
    assert edge.score(0.25) == edge.score(0.4) > 0
    assert edge.score(0.5) == 0


def test_holm_step_down_is_rechecked_when_loading_an_edge_family():
    from core.plastic.causal_credit_graph import CausalCreditGraph, CreditEdge, JoinRuleContract

    rule = JoinRuleContract(lag_bins=((0, 2),), n_shifts=99)
    # Two sources and one effect. The second rank clears 0.05 only after
    # the first one has cleared 0.025.
    first = CreditEdge("a", "b", (0, 2), None, 20, 20, (0,) * 99, 20, 0, 1000, None, 0)
    second = replace(first, source_type="c", placebo_hits=(20,) * 3 + (0,) * 96)
    graph = CausalCreditGraph(0, 1000, rule, 2, (second, first))
    assert graph.load_state(graph.save_state()) == graph
    assert second.p_value == 0.04
    with pytest.raises(ValueError, match="uncorrected"):
        replace(graph, edges=(second, replace(second, source_type="a")))


def test_join_rule_and_digest_follow_each_attribution_including_unknown(fitted):
    from core.plastic.causal_credit_graph import Candidate, EffectObservation

    graph, _, _, end = fitted
    assert graph.graph_digest == graph.save_state()[-32:].hex()
    for g in (graph, graph.load_state(graph.save_state())):
        result = g.attribute_effect(EffectObservation("unknown", end), [])
        assert result.join_rule_version == graph.join_rule_version == graph.contract.rule_id
        assert result.graph_digest == graph.graph_digest
        assert not result.candidates and result.provenance == "attributed"
        for score, status in ((0.2, "exafferent"), (0.48, "ambiguous"), (0.9, "reafferent")):
            candidate = Candidate("root", ("a", "b"), (1,), score)
            assert replace(result, candidates=(candidate,)).status == status


def test_contract_is_frozen_validated_and_sealed():
    from core.plastic.causal_credit_graph import CausalCreditGraph, JoinRuleContract

    rule = JoinRuleContract(
        rule_id="a.v3", lag_bins=((0, 3),), seed=42, min_support=2, lower_bound=0.1, upper_bound=0.8
    )
    assert rule.n_shifts == 199 and rule.hop_attenuation == 1
    g = CausalCreditGraph.fit([], [], start_s=0, end_s=100, contract=rule)
    assert g.load_state(g.save_state()).contract == rule
    assert g.graph_digest != replace(g, contract=replace(rule, seed=43)).graph_digest
    for bad in (
        dict(rule_id=" "),
        dict(lag_bins=()),
        dict(lag_bins=((0, 3), (2, 4))),
        dict(lag_bins=((1, 1),)),
        dict(n_shifts=18),
        dict(seed=True),
        dict(alpha=0),
        dict(min_support=True),
        dict(hop_attenuation=1.1),
        dict(lower_bound=0.9),
        dict(min_attributable_fraction=-1),
        dict(multiple_testing="none"),
    ):
        with pytest.raises(ValueError):
            replace(rule, **bad)


@pytest.mark.parametrize("period", [60, 197])
def test_cron_with_millisecond_jitter_is_not_evidence_of_agency(period):
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    rng = Random(12)
    starts = range(1, 20000, period)
    actions = [ActionSpan("cron", t, t, str(t)) for t in starts]
    effects = [EffectObservation("pulse", t + 1 + rng.uniform(-0.003, 0.003)) for t in starts]
    assert not CausalCreditGraph.fit(actions, effects, start_s=0, end_s=20000).edges


def test_repeated_half_train_cannot_establish_a_unique_phase():
    from core.plastic.causal_credit_graph import ActionSpan, CausalCreditGraph, EffectObservation

    rng = Random(19)
    first = [200 * i + rng.randrange(90) for i in range(40)]
    starts = first + [t + 10000 for t in first]
    actions = [ActionSpan("a", t, t, str(t)) for t in starts]
    effects = [EffectObservation("b", t + 12) for t in starts]
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=20000)
    assert not graph.edges  # the two halves are interchangeable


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
    from core.plastic.causal_credit_graph import (
        ActionSpan,
        CausalCreditGraph,
        EffectObservation,
        JoinRuleContract,
    )

    roots = [ActionSpan("a", i / 100, 1, str(i)) for i in range(100)]
    pulse = EffectObservation("b", 12)
    assert not CausalCreditGraph.fit(roots * 2, [pulse] * 20, start_s=0, end_s=500).edges
    with pytest.raises(ValueError):
        CausalCreditGraph.fit([roots[0], replace(roots[0], end_s=2)], [], start_s=0, end_s=5)
    rng = Random(98)
    times = [i * 100 + rng.randrange(60) for i in range(20)] + [2490]
    actions = [ActionSpan("a", t, t, str(t)) for t in times]
    effects = [EffectObservation("b", t + 8) for t in times]
    # Isolate the censoring question for this short recording.
    rule = JoinRuleContract(lag_bins=((8, 30),))
    graph = CausalCreditGraph.fit(actions * 2, effects, start_s=0, end_s=2500, contract=rule)
    (edge,) = graph.edges
    assert edge.trials == edge.support == 20  # the last window was cut short
    assert not CausalCreditGraph.fit(
        actions * 2, effects, start_s=0, end_s=2500, contract=replace(rule, min_support=21)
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


@pytest.mark.parametrize("attenuation", [1.0, 0.3])
def test_two_hops_need_an_actual_intermediate_and_cannot_cycle(attenuation):
    from core.plastic.causal_credit_graph import (
        ActionSpan,
        CausalCreditGraph,
        EffectObservation,
        JoinRuleContract,
    )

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
    rule = JoinRuleContract(
        lag_bins=((120, 600), (3100, 3300)), n_shifts=1999, hop_attenuation=attenuation
    )
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=end, contract=rule)
    graph = CausalCreditGraph.load_state(graph.save_state())
    first, second = sorted(graph.edges, key=lambda edge: edge.lag_bin)
    assert first.lag_bin == (120, 600) and second.lag_bin == (3100, 3300)
    for edge in (first, second):
        assert edge.p_value <= rule.alpha / graph.family_size
        assert len(edge.placebo_hits) == rule.n_shifts
        assert edge.support == 80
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
    assert cause.score == attenuation * (first.score(450) * second.score(3200))
    assert result.p_reafferent == cause.score
    cycle = EffectObservation("action_a", end + 490)
    assert not graph.attribute_effect(cycle, [root], recent_effects=[middle]).candidates
    third = EffectObservation("third", end + 6800)
    assert not graph.attribute_effect(third, [root], recent_effects=[middle, outcome]).candidates
    print(f"chain={cause.path} lags_s={cause.lags_s} score={cause.score:.6f}")


def test_simultaneous_effects_do_not_imply_an_ordered_chain():
    from core.plastic.causal_credit_graph import (
        ActionSpan,
        CausalCreditGraph,
        EffectObservation,
        JoinRuleContract,
    )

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
    rule = JoinRuleContract(lag_bins=((0, 2), (2, 8)), n_shifts=1999)
    graph = CausalCreditGraph.fit(actions, effects, start_s=0, end_s=40000, contract=rule)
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
            reversed(actions), reversed(effects), start_s=0, end_s=end, contract=_full_search()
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
            edge["placebo_hits"] = [edge["support"]] * graph.contract.n_shifts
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
    """Serial isolated pytest, inheriting affinity unless the host specifies a mask."""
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
            LD_LIBRARY_PATH=os.getenv("LD_LIBRARY_PATH", ""),
        )
        run = subprocess.run(
            [
                *(["taskset", "-c", mask] if (mask := os.getenv("MAEZ_TEST_CPU_MASK")) else []),
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--capture=no",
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
        graph = ccg.CausalCreditGraph.fit(
            actions,
            (e for e, _ in events),
            start_s=0,
            end_s=stop,
            contract=ccg.JoinRuleContract(lag_bins=((8, 30),)),
        )
        restored = graph.load_state(graph.save_state())
        query = ccg.EffectObservation("thermal_impulse", stop + 12)
        assert restored.attribute_effect(
            query, [replace(actions[0], start_s=stop, end_s=stop)]
        ).candidates
        assert not attempted and forbidden.isdisjoint(sys.modules)
        print("zero forbidden imports")
    finally:
        sys.meta_path.remove(guard)
