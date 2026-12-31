"""Phase 2B falsifiers. TEST_ONLY environments, real CPU process-channel observations.

None of these trials are ordinary life, an E1 readiness result or a live recall change.
The fixed seeds, budgets, cutoffs, controls and scoring rules live with the tests.
"""

from collections import Counter
from dataclasses import replace
import json
import math
import os
import random
import subprocess
import sys
from time import perf_counter_ns

import numpy as np
import pytest

from core.actions.os_witness import ProcessChannelWitness
from core.dispatcher.spec import CompositionSpec, SubstrateSource
from core.learning.recognition import holm_bonferroni, paired_bootstrap_ci
from core.memory.episode_builder import extract_candidate
from core.memory.m1_lived_episode_promotion import M1Config
from core.memory.memory_scoring import RecallStats, promotion_score
from core.memory.root_ancestry import RootAncestry
from core.plastic.belief_ledger import BeliefLedger
from core.plastic.meaning_ledger import CorrectionEvent, MeaningLedger, TargetRef

K = 6


def api():
    from core.memory import reconsolidation_graph as g
    from core.plastic import retrieval_policy as p

    return g, p


def atom(key, *roots):
    return RootAncestry(
        key, "source", authoritative_root_ids=roots or (key,), root_coverage="known"
    )


def model(*groups, edges=(), **options):
    g, _ = api()
    return g.ReconsolidationViewGraph(
        [[atom(key) for key in group] for group in groups], edges=edges, **options
    )


def probe(root, at, needle="x", lines=("x",)):
    """No stored success flags. The process returns whether the requested line exists."""
    g, _ = api()
    result = subprocess.run(
        ["/usr/bin/grep", "-Fxq", "--", needle], input="\n".join(lines), text=True, check=False
    )
    assert result.returncode in (0, 1)
    return g.ProcessOutcome(root, at, ProcessChannelWitness.from_completed_process(result))


def edit(graph, t, keys, op, present=True, expected=0.5, left=()):
    root = f"probe-{t}"
    graph.reactivate(root, t, keys, expected)
    outcome = probe(root, t + 1, lines=("x",) if present else ("z",))
    return graph.observe(outcome, op, left=left)


def test_process_class_preserves_code_timeout_and_unknown():
    g, _ = api()
    timeout = ProcessChannelWitness.from_timeout(subprocess.TimeoutExpired("fixture", 1))
    result = g.ProcessOutcome("timeout", 42, timeout)
    assert result.outcome_class == "timeout"
    unknown = g.ProcessOutcome("unknown", 43, replace(timeout, timed_out=False))
    assert unknown.outcome_class == "unknown"
    for outcome in (result, unknown):
        with pytest.raises(ValueError):
            outcome.after(41)
    for outcome, code in ((probe("success", 2), 0), (probe("absent", 2, lines=()), 1)):
        assert type(outcome.outcome_class) is int and outcome.outcome_class == code
        assert outcome.value == int(code == 0)


def test_explicit_epoch_seconds_and_host_integer_clocks():
    g, _ = api()
    stamp = 1798091861.1548088
    expected = 1798091861154808800
    assert probe("float", stamp).observed_at == expected
    assert probe("ns", expected).observed_at == expected
    assert probe("legacy", 43).observed_at == 43
    assert g.utc_nanoseconds(43) == 43_000_000_000
    assert g.utc_nanoseconds(stamp) == expected
    assert probe("fraction", stamp).after(1798091861.0075154) == 1
    with pytest.raises(ValueError):
        probe("same", stamp).after(stamp)
    for bad in (True, -1, math.inf, math.nan, "42"):
        with pytest.raises(ValueError):
            g.utc_nanoseconds(bad)


def test_custom_horizons_bind_replay_and_calibration(tmp_path):
    g, _ = api()
    horizons = (0.15, 0.3, 0.6, 0.99)
    edges = [g.Edge("a", "b"), g.Edge("b", "a"), g.Edge("b", "c")]
    graph = model("a", "b", "c", edges=edges, horizons=horizons)
    assert (
        graph.receipt.procedure_sha256 != model("a", "b", "c", edges=edges).receipt.procedure_sha256
    )
    assert graph.successor("a").shape == (4, 3)
    assert max(graph.calibrate("a").max_abs_errors) < 1e-9
    assert graph.query("a", 1, horizon=3) != graph.query("a", 1, horizon=0)
    for bad in (-1, 4, True, 1.5):
        with pytest.raises(ValueError):
            graph.query("a", 1, horizon=bad)
    for bad in ((), (-0.1,), (1,), (math.nan,), (True,)):
        with pytest.raises(ValueError):
            model("a", horizons=bad)
    path = tmp_path / "horizons"
    graph.save_state(path)
    restored = type(graph).load_state(path)
    assert restored.horizons == horizons and restored.state_digest == graph.state_digest


def test_replay_preserves_atom_derivation_and_epistemic_metadata(tmp_path):
    g, _ = api()
    item = replace(
        atom("a"),
        derivation_kind="measurement",
        parent_ids=("device",),
        epistemic_type={"trust_tier": "covenant", "type": "tool_observation"},
    )
    graph = g.ReconsolidationViewGraph([[item]])
    assert graph.state_digest != model("a").state_digest
    path = tmp_path / "ancestry"
    graph.save_state(path)
    restored = type(graph).load_state(path)
    assert restored.ancestry("a") == item
    restored.ancestry("a").epistemic_type.clear()
    assert restored.state_digest == graph.state_digest


def test_near_one_horizon_cannot_trigger_an_unbounded_sparse_walk():
    g, _ = api()
    edges = [g.Edge("a", "b"), g.Edge("a", "c"), g.Edge("b", "a"), g.Edge("c", "a")]
    graph = model("a", "b", "c", edges=edges, horizons=(0.999999999,), max_steps=64)
    with pytest.raises(ValueError, match="converge"):
        graph.query("a", 2)
    exact = model(
        "a", "b", edges=[g.Edge("a", "b"), g.Edge("b", "a")], horizons=(0.999999999,), max_steps=64
    )
    assert exact.query("a", 1)
    with pytest.raises(ValueError, match="converge"):
        exact.calibrate("a")


def test_segment_uses_prior_only_and_never_promotes():
    g, _ = api()
    vectors = [[1, 0]] * 7 + [[0, 1]] * 4
    history = [(atom(str(i)), vector) for i, vector in enumerate(vectors)]
    graph = g.ReconsolidationViewGraph.from_history(history, warmup=5, window=6)
    assert [n.atom_ids for n in graph.nodes] == [tuple(map(str, range(7))), ("7", "8", "9", "10")]
    assert graph.query("0", 1, allowed={"7"})[0].atom_id == "7"
    assert len(g.ReconsolidationViewGraph.from_history(history, warmup=8).nodes) == 1
    assert all(not hasattr(n, "promoted_biography") and not hasattr(n, "text") for n in graph.nodes)
    for v in ([0, 0], [math.nan, 1], [1, 2, 3]):
        with pytest.raises(ValueError):
            g.ReconsolidationViewGraph.from_history(history + [(atom("bad"), v)])


def test_sparse_resolvents_against_independent_restart_and_closed_form():
    g, _ = api()
    graph = model(
        "a",
        "b",
        "c",
        "d",
        edges=[
            g.Edge("a", "b", 2, 0, 10),
            g.Edge("a", "d", 1, 10),
            g.Edge("a", "c", 1),
            g.Edge("b", "a", 1),
            g.Edge("b", "c", 2),
        ],
    )
    for at in (9, 10):
        graph.refit(at)
        transition = np.array(
            [
                [0, 2 / 3, 1 / 3, 0] if at == 9 else [0, 0, 0.5, 0.5],
                [1 / 3, 0, 2 / 3, 0],
                [0, 0, 1, 0],
                [0, 0, 0, 1],
            ]
        )
        scores = graph.successor("a")
        for j, gamma in enumerate((0.5, 0.85, 0.97)):
            exact = np.linalg.inv(np.eye(4) - gamma * transition)[0]
            np.testing.assert_allclose(scores[j], exact, atol=1e-9)
        check = graph.calibrate("a")
        assert check.as_of == at and check.edge_contract == graph.receipt.edge_contract
        assert (
            check.topology_digest == graph.topology_digest and check.generation == graph.generation
        )
        print("calibration", at, check.max_abs_errors)
        assert len(check.max_abs_errors) == 3 and max(check.max_abs_errors) < 1e-9
        assert ("b" if at == 9 else "d") in [h.atom_id for h in graph.query("a", 3)]
    with pytest.raises(ValueError):
        model("a", "b", edges=[g.Edge("a", "b", -1)])


def test_no_retrieval_edit_or_silent_upgrade_of_unwitnessed_data():
    g, _ = api()
    graph = model("a", "b", error_threshold=0.5)
    digest = graph.topology_digest
    graph.reactivate("action", 1, ("a", "b"), 0.9)
    assert graph.topology_digest == digest
    with pytest.raises(ValueError):
        g.ProcessOutcome("action", 2, ProcessChannelWitness(1, "", ""))
    for result in (probe("other", 2), probe("action", 1)):
        with pytest.raises(ValueError):
            graph.observe(result, "MERGE")
    valid = probe("action", 2)
    assert not graph.observe(valid, "MERGE")
    with pytest.raises(ValueError):
        graph.observe(valid, "ARCHIVE")
    assert not edit(graph, 3, ("a",), "ARCHIVE")
    assert graph.topology_digest == digest
    assert graph.edit_counts == {}


@pytest.mark.parametrize("operation", ["MERGE", "BRIDGE"])
def test_echo_cannot_bridge_or_merge(operation):
    g, _ = api()
    graph = g.ReconsolidationViewGraph([[atom("a", "one", "one")], [atom("b", "one")]])
    assert not edit(graph, 1, ("a", "b"), operation, expected=0)
    assert graph.edit_counts == {}
    with pytest.raises(ValueError):
        g.ReconsolidationViewGraph([[replace(atom("a"), root_coverage="unknown")]])
    distinct = model("a", "b")
    assert edit(distinct, 1, ("a", "b"), operation, expected=0)
    assert distinct.edit_counts == {operation: 1}
    if operation == "BRIDGE":
        distinct.refit(3)
        assert [h.atom_id for h in distinct.query("a", 1)] == ["b"]
        assert len(distinct.nodes) == 2


def test_conflict_requires_two_empirical_subhistories_and_exact_partition():
    graph = model("a", "b", "c")
    assert edit(graph, 1, ("a", "b"), "MERGE", expected=0)
    parent = graph.nodes[-1]
    assert parent.parents == (0, 1)
    assert not edit(graph, 3, ("a",), "SPLIT", left=("a",))
    assert not edit(graph, 5, ("a",), "SPLIT", left=("a",))
    assert not edit(graph, 7, ("b",), "SPLIT", False, left=("a",))
    assert not edit(graph, 9, ("b",), "SPLIT", False, left=("a", "c"))
    assert edit(graph, 11, ("b",), "SPLIT", False, left=("a",))
    assert edit(graph, 13, ("c",), "ARCHIVE")
    assert graph.edit_counts == {"MERGE": 1, "SPLIT": 1, "ARCHIVE": 1}
    assert not graph.nodes[parent.view_id].active_surface
    assert [(n.atom_ids, n.authoritative_root_ids, n.parents) for n in graph.nodes[-2:]] == [
        (("a",), ("a",), (parent.view_id,)),
        (("b",), ("b",), (parent.view_id,)),
    ]
    assert graph.recoverability() == 1
    for n in graph.nodes:
        assert graph.recover(n.view_id) == n.atom_ids
        assert n.receipt.max_hops_to_layer0 <= 2 and n.receipt.replay_reproducible
    aligned = model("ab")
    for i, key in enumerate("aabb"):
        assert not edit(aligned, 2 * i, (key,), "SPLIT", left=("a",))


def test_random_edits_only_in_placebo_and_exact_or_refused():
    graph = model("ab", "c", "d", "e")
    counts = dict(SPLIT=1, MERGE=1, ARCHIVE=1)
    with pytest.raises(ValueError):
        graph.apply_random_edits_control(counts, seed=1)
    control = model("ab", "c", "d", "e", control=True)
    control.apply_random_edits_control(counts, seed=1)
    assert control.edit_counts == counts and control.recoverability() == 1
    digest = control.state_digest
    with pytest.raises(ValueError):
        control.apply_random_edits_control({"ARCHIVE": 10}, seed=1)
    assert digest == control.state_digest


def candidates(per=2):
    _, p = api()
    return tuple(
        p.Candidate(f"{path}/{i}", path, 1 - i * 0.1, 3, float(j == 0))
        for j, path in enumerate(p.PATHS)
        for i in range(per)
    )


def test_exact_unique_ordered_packet_source_and_trust():
    _, p = api()
    router = p.CoEvolvingRetrievalPolicy(seed=123)
    assert 5000 <= router.parameter_count <= 50000
    context = p.Context(0, 0.2, -0.5)
    pool = candidates()
    unsafe = replace(pool[0], external_untrusted=True, z=500)
    packet = router.rank(context, [unsafe, *pool[1:], pool[1]], k=K)
    assert len({s.atom_id for s in packet}) == K
    assert [s.utility for s in packet] == sorted((s.utility for s in packet), reverse=True)
    assert all(
        s.pathway in p.PATHS and s.generation == 3 and s.policy_generation == 0 for s in packet
    )
    assert router.rank(context, [unsafe], k=1)[0].utility <= 0
    spec = CompositionSpec.from_dict(
        dict(
            substrate_sources=["LIVED_GRAPH"],
            external_sources=[],
            composition_hint="SUBSTRATE_ONLY",
            provenance_framing="SUBSTRATE_ONLY_NO_FRESH_VALIDATION",
            inventory_witness="PRESENT",
            source_availability={"LIVED_GRAPH": "EXECUTABLE_PRESENT"},
            availability_limitations=[],
            freshness_window=None,
            trust_scope_union=None,
        )
    )
    graph_pool = [replace(c, source=SubstrateSource.LIVED_GRAPH) for c in pool]
    assert all(
        s.source == SubstrateSource.LIVED_GRAPH
        for s in router.rank(
            context,
            graph_pool + [replace(pool[0], source=SubstrateSource.PRIVATE_THOUGHTS, z=100)],
            k=K,
            spec=spec,
        )
    )
    with pytest.raises(ValueError):
        router.rank(context, pool[:2], k=K)
    for change in (dict(pathway=""), dict(z=math.nan), dict(external_untrusted=0)):
        with pytest.raises(ValueError):
            replace(pool[0], **change)
    with pytest.raises(ValueError):
        router.rank(context, [replace(pool[0], pathway="approval")], k=1)
    for name in ("approval", "engagement", "flattery", "recall_count", "exposure"):
        with pytest.raises(TypeError):
            router.update(**{name: 1})


def test_negative_trusted_utility_still_precedes_untrusted():
    _, p = api()
    trusted, external = candidates()[:2]
    pool = [replace(external, z=99, external_untrusted=True), replace(trusted, z=-4)]
    packet = p.CoEvolvingRetrievalPolicy().rank(p.Context(0, 0, 0), pool, k=2)
    assert [s.external_untrusted for s in packet] == [False, True]


@pytest.mark.parametrize(
    "key, value",
    [
        ("bandwidth", 0.2),
        ("step_size", 0.15),
        ("temperature", 0.8),
        ("pathways", ("sensor", "age")),
        ("context_dim", 4),
        ("owner_speaker_id", "bond-b"),
    ],
)
def test_policy_configuration_seals_procedure_and_checkpoint(key, value, tmp_path):
    _, p = api()
    cls = p.CoEvolvingRetrievalPolicy
    policy = cls(**{key: value})
    assert policy.receipt.procedure_sha256 != cls().receipt.procedure_sha256
    assert policy._snapshot()[key] == value
    path = tmp_path / key
    policy.save_state(path)
    assert cls.load_state(path).state_digest == policy.state_digest


def test_numeric_context_and_pathways_are_bounded_and_frozen(tmp_path):
    _, p = api()
    policy = p.CoEvolvingRetrievalPolicy(pathways=("sensor", "age"), context_dim=2)
    features = np.array([0.1, 0.2])
    pool = (p.Candidate("a", "sensor", 1, 0, 1), p.Candidate("b", "age", 0, 0, 0))
    ticket = policy.predict("r", 1, features, pool, k=1)
    features[:] = 1
    assert ticket.context == (0.1, 0.2) and ticket.without == (0, None)
    path = tmp_path / "pending"
    policy.save_state(path)
    other = type(policy).load_state(path)
    outcome = probe("r", 2)
    assert policy.update(outcome) == other.update(outcome) == (1, None)
    assert policy.state_digest == other.state_digest
    for bad in ([0], [0, -2], [0, math.inf], [True, 0], "12", [[0], [1]]):
        with pytest.raises(ValueError):
            policy.rank(bad, pool, k=1)
    for options in (
        dict(pathways=()),
        dict(pathways=("a", "a")),
        dict(bandwidth=0),
        dict(temperature=-1),
        dict(step_size=math.nan),
        dict(context_dim=0),
        dict(owner_speaker_id=" "),
    ):
        with pytest.raises(ValueError):
            type(policy)(**options)


def test_corrections_are_read_only_even_for_counterfactual_packets(tmp_path):
    _, p = api()
    ctx = p.Context(1, 0, 0)
    policy = p.CoEvolvingRetrievalPolicy()
    a, b = candidates()[::2][:2]
    ledger = MeaningLedger(db_path=tmp_path / "meaning.db")
    ledger.record_correction(
        CorrectionEvent(
            "e",
            "owner",
            "standing",
            "key",
            "rebind",
            rejects=(TargetRef("memory", a.atom_id),),
            binds=TargetRef("memory", b.atom_id),
        ),
        owner_authenticated=True,
    )
    policy.update_meaning(ledger.snapshot(), "key")
    assert policy.rank(ctx, [a, b], k=1, cue="key")[0].atom_id == b.atom_id
    ticket = policy.predict("root", 1, ctx, [a, b], k=1, cue="key")
    assert ticket.packet[0].atom_id == a.atom_id and ticket.without[0] == b.probability
    other = p.CoEvolvingRetrievalPolicy(owner_speaker_id="bond-b")
    with pytest.raises(ValueError):
        other.update_meaning(ledger.snapshot(), "key")
    other.update_meaning(
        MeaningLedger(db_path=tmp_path / "b.db", speaker_id="bond-b").snapshot(), "key"
    )


def _verify_claim(policy, ledger, index, verdict):
    _, p = api()
    cid = ledger.record_claim(
        f"claim-{index}",
        "yes",
        domain="verifiable_world",
        source_kind="tool_witness",
        prior_confidence=0.8,
    )
    candidate = replace(candidates()[0], atom_id=f"belief_claim:{cid}", probability=0.8)
    policy.predict_belief(p.Context(1, 0, 0), candidate, ledger.get_claim(cid))
    ledger.record_verification(
        cid,
        verdict=verdict,
        verifier_kind="empirical_sensor",
        evidence_ref=f"independent-{index}",
        self_selected=False,
    )
    return policy.update_belief(ledger.get_claim(cid))


def test_belief_lift_uses_prior_verified_marginal_across_replay(tmp_path):
    _, p = api()
    policy = p.CoEvolvingRetrievalPolicy()
    ledger = BeliefLedger(db_path=tmp_path / "belief.db")
    assert _verify_claim(policy, ledger, 1, "confirmed") == pytest.approx(0.25 - 0.04)
    policy.save_state(tmp_path / "saved")
    policy = type(policy).load_state(tmp_path / "saved")
    assert _verify_claim(policy, ledger, 2, "refuted") == pytest.approx((2 / 3) ** 2 - 0.64)
    assert _verify_claim(policy, ledger, 3, "confirmed") == pytest.approx(0.25 - 0.04)


def test_belief_and_process_credit_do_not_share_weights(tmp_path):
    _, p = api()
    policy = p.CoEvolvingRetrievalPolicy()
    ledger = BeliefLedger(db_path=tmp_path / "belief.db")
    before = policy._snapshot()["weights"]
    _verify_claim(policy, ledger, 1, "confirmed")
    assert policy._snapshot()["weights"] == before
    testimony = policy._snapshot()["belief_weights"]
    assert np.any(testimony)
    policy.predict("r", 1, p.Context(1, 0, 0), candidates(), k=1)
    policy.update(probe("r", 2))
    assert policy._snapshot()["weights"] != before
    assert policy._snapshot()["belief_weights"] == testimony


def test_belief_priors_cannot_enter_either_side_of_exit_credit():
    _, p = api()
    policy = p.CoEvolvingRetrievalPolicy()
    a, b, c = candidates()[::2][:3]
    claim = replace(a, atom_id="belief_claim:1", z=50, probability=0.8)
    pool = [claim, b, replace(c, probability=1)]
    ctx = p.Context(0, 0, 0)
    assert policy.rank(ctx, pool, k=1)[0].atom_id == claim.atom_id
    ticket = policy.predict("exit", 1, ctx, pool, k=1)
    assert ticket.packet[0].atom_id == b.atom_id and ticket.without[1] == 1


def test_mechanical_loo_uses_precommitted_forecasts_only_and_once():
    _, p = api()
    router = p.CoEvolvingRetrievalPolicy()
    ctx = p.Context(1, 0, 0)
    ticket = router.predict("a", 1, ctx, candidates(), k=K)
    assert ticket.probability == pytest.approx(1 / 6)
    result = probe("a", 2)
    before = router.state_digest
    with pytest.raises(ValueError):
        router.update(replace(result, observed_at=1))
    assert before == router.state_digest
    credit = router.update(result)
    assert credit[0] == pytest.approx(1 - (1 - 1 / 6) ** 2)
    assert all(x < 0 for x in credit[1:])
    with pytest.raises(ValueError):
        router.update(result)
    mixed = [replace(c, external_untrusted=i == 0) for i, c in enumerate(candidates())]
    router.predict("b", 3, ctx, mixed, k=K)
    assert router.update(probe("b", 4))[0] is None
    assert router.rank(ctx, [mixed[0]], k=1)[0].utility <= 0


def test_native_ledger_credit_requires_prospective_independent_verification_and_polarity(tmp_path):
    _, p = api()
    router = p.CoEvolvingRetrievalPolicy()
    ctx = p.Context(1, 0, 0)
    ledger = BeliefLedger(db_path=tmp_path / "belief.db")
    for index, selected in enumerate((True, False)):
        cid = ledger.record_claim(
            f"topic{index}",
            "yes",
            domain="verifiable_world",
            source_kind="tool_witness",
            prior_confidence=0.8,
        )
        pointer = replace(candidates()[0], atom_id=f"belief_claim:{cid}", probability=0.8)
        prior = ledger.get_claim(cid)
        router.predict_belief(ctx, pointer, prior)
        with pytest.raises(ValueError):
            router.predict_belief(ctx, replace(pointer, pathway="recency"), prior)
        ledger.record_verification(
            cid,
            verdict="confirmed",
            verifier_kind="empirical_sensor",
            self_selected=selected,
            evidence_ref=f"independent-{index}",
        )
        verified = ledger.get_claim(cid)
        if selected:
            with pytest.raises(ValueError):
                router.update_belief(verified)
        else:
            assert router.update_belief(verified) == pytest.approx(0.25 - 0.04)
            with pytest.raises(ValueError):
                router.update_belief(verified)
    meanings = MeaningLedger(db_path=tmp_path / "meaning.db")
    bad, good = candidates()[:2]
    correction = CorrectionEvent(
        "e",
        "owner",
        "standing",
        "key",
        "rebind",
        rejects=(TargetRef("memory", bad.atom_id),),
        binds=TargetRef("memory", good.atom_id),
    )
    seq = meanings.record_correction(correction, owner_authenticated=True)
    earlier = meanings.snapshot()
    router.update_meaning(earlier, "key")
    before = router.state_digest
    router.update_meaning(meanings.snapshot(), "unrelated")
    assert before == router.state_digest
    assert router.rank(ctx, [bad, good], k=1, cue="key")[0].atom_id == good.atom_id
    assert router.rank(ctx, [bad, good], k=1, cue="other")[0].atom_id == bad.atom_id
    meanings.record_correction(
        CorrectionEvent("e2", "owner", "standing", "key", "retract", retracts_seq=seq),
        owner_authenticated=True,
    )
    router.update_meaning(meanings.snapshot(), "key")
    assert router.rank(ctx, [bad, good], k=1, cue="key")[0].atom_id == bad.atom_id
    fresh = p.CoEvolvingRetrievalPolicy()
    fresh.update_meaning(meanings.snapshot(), "key")
    assert fresh.generation == 0
    fresh.save_state(tmp_path / "fresh")
    with pytest.raises(ValueError):
        type(fresh).load_state(tmp_path / "fresh").update_meaning(earlier, "key")


def test_alternation_locks_are_effective_during_iteration_and_refit():
    _, p = api()
    graph, router = model("a", "b"), p.CoEvolvingRetrievalPolicy()
    graph.reactivate("join", 1, ("a", "b"), 0.1)
    router.predict("join", 1, p.Context(0, 0, 1), candidates(), k=K)
    result = probe("join", 2)
    before = graph.state_digest

    def wake():
        with pytest.raises(RuntimeError):
            graph.observe(result, "MERGE")
        yield result

    def sleep():
        with pytest.raises(RuntimeError):
            router.update(result)
        yield (result, "MERGE", ())

    receipt = router.co_evolve_epoch(graph, wake(), sleep(), as_of=3)
    assert receipt.graph_wake == before and receipt.policy_sleep == router.state_digest
    assert graph.edit_counts == {"MERGE": 1} and graph.as_of == 3 and router.generation == 1
    assert graph.state_digest != before


def test_deterministic_rebuild_checkpoint_and_continuation(tmp_path):
    g, p = api()

    def replay():
        graph = model("a", "b", "c", edges=[g.Edge("a", "c")])
        policy = p.CoEvolvingRetrievalPolicy(seed=11)
        graph.reactivate("r", 1, ("a", "b"), 0.2)
        policy.predict("r", 1, p.Context(1, 0, 0), candidates(), k=K)
        result = probe("r", 2)
        policy.co_evolve_epoch(graph, [result], [(result, "MERGE", ())], as_of=3)
        graph.reactivate("s", 4, ("b",), 0.9)
        policy.predict("s", 4, p.Context(0, 1, 0), candidates(), k=K)
        return graph, policy

    pairs = tuple(zip(replay(), replay(), strict=True))
    pending = probe("s", 5, lines=("y",))
    for original, rebuilt in pairs:
        assert original.state_digest == rebuilt.state_digest and original.receipt == rebuilt.receipt
        assert original.receipt.replay_reproducible and len(original.receipt.procedure_sha256) == 64
        path = tmp_path / type(original).__name__
        copy = path.with_suffix(".reloaded")
        original.save_state(path)
        with pytest.raises(FileExistsError):
            original.save_state(path)
        restored = type(original).load_state(path)
        restored.save_state(copy)
        assert copy.read_bytes() == path.read_bytes()
        assert (
            original.state_digest
            == restored.state_digest
            == json.loads(path.read_bytes())["state_digest"]
        )
        if isinstance(original, g.ReconsolidationViewGraph):
            assert original.query("a", 1) == restored.query("a", 1)
            for obj in (original, restored):
                obj.observe(pending, "ARCHIVE")
        else:
            for obj in (original, restored):
                obj.update(pending)
        assert original.state_digest == restored.state_digest
        raw = json.loads(path.read_bytes())
        raw["seed"] += 1
        path.write_text(json.dumps(raw))
        with pytest.raises(ValueError):
            type(original).load_state(path)


# The prefix has ambiguous episodes. Each switch has two modes, two opaque
# outlets, and an older route that may or may not still be predictive.
def topology_fixture():
    g, _ = api()
    world = random.Random(1901)
    timers = M1Config()
    groups, edges, votes, static, history = [], [], {}, [], []
    current = {}
    prefix_routes = {}
    outlets = world.sample(range(32), 32)
    triggers = Counter()
    window = []
    t = 0
    for switch in range(16):
        a = 2 * switch
        pair = outlets[a : a + 2]
        prior = world.sample(pair, 2)
        future = world.sample(pair, 2)
        # Three independent boundary mechanisms in the static arm.
        members = [f"q{a}", f"q{a + 1}", f"extra{a}"]
        if switch % 3 == 2:
            members.append(f"extra{a + 1}")
        for i, key in enumerate(members):
            gap = 1000 if i == 0 and switch % 3 == 1 else 10
            text = (
                "we still need to revisit this" if i == 0 and switch % 3 == 2 else "hey you good?"
            )
            detected = extract_candidate({"id": key, "document": text})
            if window and (
                detected
                or gap >= timers.silence_boundary_seconds
                or len(window) >= timers.max_turn_pairs
            ):
                triggers[
                    "detector"
                    if detected
                    else "timer"
                    if gap >= timers.silence_boundary_seconds
                    else "turns"
                ] += 1
                static.append(window)
                window = []
            t += gap
            window.append(key)
            history.append((atom(key), [1, 0] if switch % 2 else [0, 1]))
        for side, q in enumerate((a, a + 1)):
            prefix_routes[switch, side] = f"out{pair[side]}"
            current[q] = future[side]
            for key in (f"in{q}", f"old{q}", f"out{pair[side]}"):
                groups.append([key])
            edges.extend([g.Edge(f"q{q}", f"in{q}", 4), g.Edge(f"q{q}", f"old{q}", 2)])
            for dest in pair:
                edges.append(g.Edge(f"q{q}", f"out{dest}"))
            for j in range(K):
                leaf = f"leaf{pair[side]}.{j}"
                groups.append([leaf])
                votes[leaf] = side
                edges.extend(
                    [
                        g.Edge(f"out{pair[side]}", leaf, K - j),
                        g.Edge(f"old{q}", f"leaf{prior[side]}.{j}", K - j),
                    ]
                )
    static.append(window)
    assert set(triggers) == {"timer", "detector", "turns"}
    episodes = g.ReconsolidationViewGraph.from_history(history, window=2, warmup=2)
    segmented = [list(node.atom_ids) for node in episodes.nodes]
    # Hold the prefix partition constant to isolate the effect of editing.
    assert static == segmented and len(static) == 16
    layer0 = {key: (key,) for group in groups + static for key in group}
    arms = [
        model(*(groups + base), edges=edges, control=control)
        for base, control in ((static, False), (segmented, True), (segmented, False))
    ]
    return arms, votes, current, layer0, t, prefix_routes


def packet_for(graph, q, votes):
    hits = graph.query(f"q{q}", K, allowed=votes)
    ids = [h.atom_id for h in hits]
    # Same prefix-only fallback when random archiving disconnects a cue.
    if len(ids) < K:
        for key in votes:
            if graph.is_active(key) and key not in ids:
                ids.append(key)
                if len(ids) == K:
                    break
    assert len(set(ids)) == K
    return ids


def test_longitudinal_quartile_topology():
    rng = random.Random(29035)
    arms, votes, environment, layer0, t, prefix_routes = topology_fixture()
    static, placebo, graph = arms
    schedule = list(range(16))
    rng.shuffle(schedule)
    quarters = []

    def trial(q, keys, op, left=()):
        nonlocal t
        t += 2
        # Build predictions from the retrieved prefix before sampling the next
        # route. The prior for an unreachable branch is Beta(1,1).
        hits = graph.query(keys[0], K, allowed=votes)
        pred = (1 + sum(votes[h.atom_id] for h in hits)) / (2 + len(hits))
        root = f"switch-{t}"
        graph.reactivate(root, t, keys, pred)
        dest = environment[q]
        event = probe(root, t + 1, "1", (str(votes[f"leaf{dest}.0"]),))
        graph.observe(event, op, left=left)
        return event.value

    for quarter in range(4):
        before = Counter(graph.edit_counts)
        for switch in schedule[4 * quarter : 4 * quarter + 4]:
            a, b = 2 * switch, 2 * switch + 1
            seen = {a: Counter(), b: Counter()}
            for q in (a, b, a, b):
                observed = trial(q, (f"q{q}",), "SPLIT", left=(f"q{a}",))
                seen[q][observed] += 1
            for q in (a, b):
                # Candidate route from repeated co-occurrence in the preceding
                # trials. The archived branch has to fail on its own next trial.
                vote, count = seen[q].most_common(1)[0]
                if count >= 2:
                    trial(q, (f"in{q}", prefix_routes[switch, vote]), "MERGE")
                trial(q, (f"old{q}",), "ARCHIVE")
        delta = Counter(graph.edit_counts) - before
        assert delta["SPLIT"] == 4 and delta["MERGE"] == 8
        placebo.apply_random_edits_control(delta, seed=100 + quarter)
        assert placebo.edit_counts == graph.edit_counts
        packets = []
        for arm in arms:
            arm.refit(t + 1)
            assert arm.recoverability(layer0) == 1
            packets.append([packet_for(arm, q, votes) for q in range(32)])
        trials = []
        for q in list(range(32)) * 4:
            t += 1
            actual = environment[q ^ int(rng.random() < 0.08)]
            target = f"leaf{actual}.{rng.randrange(K)}"
            y = votes[target]
            row = []
            for ranked in packets:
                hit = int(target in ranked[q])
                control = int(target in ranked[q ^ 1])
                pred = (1 + sum(votes[key] for key in ranked[q])) / (K + 2)
                row.append(
                    (hit, hit - control, (pred - y) ** 2, -math.log(pred if y else 1 - pred))
                )
            trials.append(row)
        quarters.append(np.mean(trials, axis=0))
    assert 0 < graph.edit_counts["ARCHIVE"] < 32
    scores = np.array(quarters)
    slope = np.polyfit(np.arange(1, 5), scores[:, 2, 1], 1)[0]
    means = scores.mean(axis=0)
    print(
        "topology",
        json.dumps(
            dict(
                columns=["recall", "delta", "brier", "logloss"],
                arms=["static", "random", "graph"],
                quartiles=scores.tolist(),
                means=means.tolist(),
                slope=slope,
                edits=graph.edit_counts,
                reachability=graph.recoverability(layer0),
            )
        ),
    )
    assert slope > 0 and (np.diff(scores[:, 2, 1]) > 0).all()
    for baseline in means[:2]:
        assert means[2, 0] > baseline[0] and means[2, 1] > baseline[1]
        assert (means[2, 2:] < baseline[2:]).all()


# Synthetic noisy membership world. Three contexts, six competing binary cues.
# The action checks one of three line identities in an independent process.
# The router sees only context and old pointers, never this action's input or exit.
def stream():
    rng = random.Random(32042)
    for i in range(800):
        regime = rng.randrange(3)
        bits = tuple(rng.randrange(2) for _ in range(6))
        lines = tuple(str(j) for j in range(3) if bits[j] ^ int(rng.random() < 0.1))
        yield i, regime, bits, lines


def context(regime):
    return api()[1].Context(*(int(i == regime) for i in range(3)))


def bank(history):
    """Exact same situation contract and atom pool in donor and recipient."""
    g, p = api()
    groups, edges, observations = [], [], {}
    for (i, regime, bits, _), outcome in history:
        key = f"h{i}"
        groups.append([key])
        observations[key] = outcome.value
        for j in range(len(p.PATHS)):
            cue = f"{regime}.{j}.{bits[j]}"
            hub = "via" + cue
            edges.append(g.Edge(hub, key))
    for regime in range(3):
        for j in range(len(p.PATHS)):
            for bit in range(2):
                cue = f"{regime}.{j}.{bit}"
                groups.extend([[cue], ["via" + cue]])
                edges.append(g.Edge(cue, "via" + cue))
    return model(*groups, edges=edges), observations


def alternatives(graph, observations, regime, bits):
    # Six synthetic channels use the same two-hop machinery on different cue
    # features. Compare each score against the matched complementary cue.
    _, p = api()
    pool = []
    for j, path in enumerate(p.PATHS):

        def retrieve(bit, j=j):
            return graph.query(
                f"{regime}.{j}.{bit}", len(observations), allowed=observations, horizon=j % 3
            )

        matches = retrieve(bits[j])
        paired = {h.atom_id: h.score for h in retrieve(1 - bits[j])}
        # Balanced binary control cue: mean=(a+b)/2, sd=abs(a-b)/2.
        rate = (1 + sum(observations[h.atom_id] for h in matches)) / (2 + len(matches))
        for h in sorted(matches, key=lambda h: int(h.atom_id[1:]), reverse=True)[:K]:
            diff = h.score - paired.get(h.atom_id, 0.0)
            z = float(np.sign(diff))
            pool.append(p.Candidate(h.atom_id, path, z, h.generation, rate))
    # Interleave at equal within-path rank to break equal-z ties fairly.
    return [c for rank in range(K) for c in pool[rank::K]]


def exposure(telemetry, packet, i, r, bits):
    # Freeze baseline exposure from the equal arm during training only.
    for c in packet:
        stats = telemetry.setdefault(c.atom_id, RecallStats(c.atom_id))
        stats.recall_count += 1
        stats.max_relevance = max(stats.max_relevance, c.utility)
        stats.last_recalled_at = (i - 239) * 86400
        stats.recall_days.append(str(i))
        stats.query_hashes = list(set(stats.query_hashes) | {str((r, bits))})


def fixed_floors(pool, telemetry):
    # The three synthetic section memberships are stable per pointer.
    # Use the actual telemetry scorer. Reserve 2 per pool, then spill unused
    # slots to global score order as in lived_recall's default mode.
    scored = []
    for c in pool:
        stats = replace(telemetry.get(c.atom_id, RecallStats(c.atom_id)), max_relevance=c.z)
        scored.append((promotion_score(stats, now=241 * 86400), c))
    taken = {}
    ranked = sorted(scored, key=lambda pair: -pair[0])
    for section in range(3):
        n = len(taken)
        for _, c in ranked:
            if int(c.atom_id[1:]) % 3 == section:
                taken.setdefault(c.atom_id, c)
            if len(taken) == n + 2:
                break
    for _, c in ranked:
        if len(taken) == K:
            break
        taken.setdefault(c.atom_id, c)
    return tuple(taken.values())


def paired(diffs):
    rng = np.random.default_rng(2912)
    low, high = paired_bootstrap_ci(diffs, resamples=10000, seed=2912)
    # Two-sided Monte Carlo paired randomization with plus-one correction.
    null = (rng.choice([-1, 1], size=(9999, len(diffs))) * diffs).mean(axis=1)
    p = (1 + int((abs(null) >= abs(np.mean(diffs))).sum())) / 10000
    return dict(lift=float(np.mean(diffs)), ci=[float(low), float(high)], p=p)


def test_policy_heldout_and_joint_layer1_swap(tmp_path):
    g, p = api()
    rows = list(stream())

    def execute(row):
        i, regime, _, lines = row
        return probe(f"trial-{i}", 2 * i + 1, str(regime), lines)

    # Destroy cue-to-outcome associations within each training block only.
    # Permute situations as units, retaining each original exit and root.
    rng = random.Random(456)
    states = []
    first = [execute(row) for row in rows[:240]]
    for shuffled in (False, True):
        prior = rows[:240]
        if shuffled:
            rng.shuffle(prior)
        graph, observations = bank(
            [
                ((i, *row[1:]), outcome)
                for i, (row, outcome) in enumerate(zip(prior, first, strict=True))
            ]
        )
        router = p.CoEvolvingRetrievalPolicy(seed=41)
        states.append((graph, router, observations))
    telemetry = {}
    equal = p.CoEvolvingRetrievalPolicy(seed=41)
    training = rows[240:480]
    permuted = rng.sample(training, len(training))
    for real, shuffled in zip(training, permuted, strict=True):
        i = real[0]
        for (graph, router, observations), (_, r, bits, _) in zip(
            states, (real, shuffled), strict=True
        ):
            pool = alternatives(graph, observations, r, bits)
            if graph is states[0][0]:
                exposure(telemetry, equal.rank(context(r), pool, k=K), i, r, bits)
            ticket = router.predict(f"trial-{i}", 2 * i, context(r), pool, k=K)
            if i % 24 == 23:
                graph.reactivate(
                    f"trial-{i}",
                    2 * i,
                    tuple(s.atom_id for s in ticket.packet[:2]),
                    ticket.probability,
                )
        outcome = execute(real)
        for graph, router, _ in states:
            if i % 24 == 23:
                router.co_evolve_epoch(graph, [outcome], [(outcome, "BRIDGE", ())], as_of=2 * i + 1)
            else:
                router.update(outcome)
    assert len({s.recall_count for s in telemetry.values()}) > 1
    assert len({len(s.query_hashes) for s in telemetry.values()}) > 1
    # Transplant both components into the same evaluator via disk, no fitted
    # state on the recipient side and no fitting on held-out queries.
    recipient = []
    for index, (graph, router, observations) in enumerate(states):
        graph_file, policy_file = tmp_path / f"graph-{index}", tmp_path / f"policy-{index}"
        graph.save_state(graph_file)
        router.save_state(policy_file)
        recipient.append(
            (
                g.ReconsolidationViewGraph.load_state(graph_file),
                p.CoEvolvingRetrievalPolicy.load_state(policy_file),
                observations,
            )
        )
    (graph, router, obs), (wrong, swapped, obs2) = recipient
    assert graph.edit_counts.get("BRIDGE", 0) > 0
    assert (
        obs == obs2
        and graph.state_digest != wrong.state_digest
        and router.state_digest != swapped.state_digest
    )
    assert graph.receipt.procedure_sha256 == wrong.receipt.procedure_sha256
    assert router.receipt.procedure_sha256 == swapped.receipt.procedure_sha256
    losses = []
    for row in rows[480:]:
        _, r, bits, _ = row
        pool = alternatives(graph, obs, r, bits)
        donor = alternatives(wrong, obs2, r, bits)
        ctx = context(r)
        packets = [
            fixed_floors(pool, telemetry),
            equal.rank(ctx, pool, k=K),
            router.rank(ctx, pool, k=K),
            swapped.rank(ctx, donor, k=K),
            swapped.rank(ctx, pool, k=K),
            router.rank(ctx, donor, k=K),
        ]
        assert all(len({s.atom_id for s in packet}) == K for packet in packets)
        predictions = [sum(s.probability for s in packet) / K for packet in packets]
        y = execute(row).value
        losses.append([(prob - y) ** 2 for prob in predictions])
    data = np.array(losses)
    results = {
        key: paired(data[:, i] - data[:, 2])
        for i, key in (
            (0, "static"),
            (1, "equal"),
            (3, "swap"),
            (4, "router_only"),
            (5, "graph_only"),
        )
    }
    print(
        "policy",
        json.dumps(
            dict(
                n=len(data),
                arms=["static", "equal", "policy", "swap", "router_only", "graph_only"],
                graph_edits=graph.edit_counts,
                brier=data.mean(axis=0).tolist(),
                paired=results,
            )
        ),
    )
    assert all(x["ci"][0] > 0 and x["p"] < 0.01 for x in results.values())
    assert all(holm_bonferroni({k: v["p"] for k, v in results.items()}, alpha=0.01).values())


def test_online_p95():
    g, p = api()
    n = 1024
    graph = model(
        *[[str(i)] for i in range(n)],
        edges=[g.Edge(str(i), str(j)) for i in range(n) for j in (2 * i + 1, 2 * i + 2) if j < n],
    )
    router = p.CoEvolvingRetrievalPolicy(seed=1)
    pool = candidates(8)
    times = []
    for i in range(550):
        ctx = context(i % 3)
        start = perf_counter_ns()
        packet = router.rank(ctx, pool, k=K)
        middle = perf_counter_ns()
        hits = graph.query(str(i % 100), K)
        end = perf_counter_ns()
        assert len(packet) == len(hits) == K
        if i >= 50:
            times.append(((middle - start) / 1e6, (end - middle) / 1e6))
    latency = np.percentile(times, 95, axis=0)
    print("p95_ms", latency.tolist())
    assert latency[0] < 0.3 and latency[1] < 2


def test_clean_interpreter_no_tensor_or_model_import():
    code = """
import os,sys
forbidden=('torch','cuda','llm','tensorflow','jax','cupy')
attempts=[]
def audit(event,args):
    if event=='import' and any(s in args[0].lower() for s in forbidden):
        attempts.append(args[0])
        raise AssertionError(args[0])
sys.addaudithook(audit)
from core.memory.reconsolidation_graph import ReconsolidationViewGraph,Edge
from core.memory.root_ancestry import RootAncestry
from core.plastic.retrieval_policy import CoEvolvingRetrievalPolicy,Candidate,Context
a,b=[RootAncestry(x,'source',(),(x,),'known') for x in 'ab']
graph=ReconsolidationViewGraph([[a],[b]],edges=[Edge('a','b')])
assert graph.query('a',1)
router=CoEvolvingRetrievalPolicy()
assert router.rank(Context(0,0,0),[Candidate('b','sr_short',1,0,.5)],k=1)
assert not attempts and not any(s in name.lower() for name in sys.modules for s in forbidden)
assert len(os.listdir('/proc/self/task'))<=2
"""
    subprocess.run(
        [sys.executable, "-B", "-c", code],
        check=True,
        env=dict(os.environ, OPENBLAS_NUM_THREADS="2", OMP_NUM_THREADS="2", MKL_NUM_THREADS="2"),
    )


def test_registered_outcomes_cannot_be_relabelled_or_backdated():
    graph = model("a", "b")
    graph.reactivate("x", 1, ("a",), 0.8)
    exit_record = probe("x", 100)
    assert not graph.observe(exit_record, "ARCHIVE")
    with pytest.raises(ValueError):
        replace(exit_record, execution_root_id="unrelated")
    with pytest.raises(ValueError):
        graph.reactivate("backdated", 2, ("a",), 0.1)


def test_batch_accepts_disjoint_edits_and_rejects_stale_and_future():
    _, p = api()
    router = p.CoEvolvingRetrievalPolicy()
    graph = model("a", "b", "c", "d")
    for i, keys in enumerate((("a", "b"), ("c", "d"), ("d",))):
        graph.reactivate(str(i), 1, keys, 0.05)
    router.predict("2", 1, p.Context(1, 0, 0), candidates(), k=K)
    observations = [probe(str(i), 2 + i) for i in range(3)]
    router.co_evolve_epoch(graph, [], [(e, "MERGE", ()) for e in observations[:2]], as_of=3)
    assert graph.edit_counts == {"MERGE": 2}
    with pytest.raises(ValueError):
        graph.observe(observations[-1], "ARCHIVE")
    before = router.state_digest
    with pytest.raises(ValueError):
        router.co_evolve_epoch(graph, [observations[-1]], [], as_of=3)
    assert router.state_digest == before
    original = graph.state_digest
    with pytest.raises(ValueError):
        router.co_evolve_epoch(
            graph, [observations[-1]], [(observations[-1], "ARCHIVE", ())], as_of=4
        )
    assert (router.state_digest, graph.state_digest) == (before, original)
    assert edit(graph, 5, ("c",), "ARCHIVE")
    with graph.frozen():
        assert graph.query("a", 1)[0].atom_id == "b"


def test_exact_control_interleaving():
    graph = model("a", "b", control=True)
    counts = {"BRIDGE": 1, "MERGE": 1, "SPLIT": 1, "ARCHIVE": 2}
    graph.apply_random_edits_control(counts, seed=5)
    assert graph.edit_counts == counts and graph.recoverability() == 1


def test_mixed_view_cannot_launder_echo_endpoints():
    g, _ = api()
    graph = g.ReconsolidationViewGraph([[atom("a", "r"), atom("b", "s")], [atom("c", "r")]])
    assert not edit(graph, 1, ("a", "c"), "BRIDGE", expected=0)
    control = g.ReconsolidationViewGraph(
        [[atom("a", "r"), atom("b", "s")], [atom("c", "r")]], control=True
    )
    control.apply_random_edits_control({"MERGE": 1}, seed=0)
    assert control.edit_counts == {"MERGE": 1}


def test_no_comparable_loo_remains_unknown():
    _, p = api()
    router = p.CoEvolvingRetrievalPolicy()
    router.predict("one", 1, p.Context(1, 0, 0), candidates(1), k=K)
    assert router.update(probe("one", 2)) == (None,) * 6 and router.generation == 0


def test_segmentation_procedure_binding_and_external_recoverability(tmp_path):
    g, _ = api()
    history = [(atom(str(i)), [1, 0]) for i in range(8)]
    a, b = [g.ReconsolidationViewGraph.from_history(history, warmup=w) for w in (2, 5)]
    assert a.receipt.procedure_sha256 != b.receipt.procedure_sha256
    original = {ref.artifact_id: ref.authoritative_root_ids for ref, _ in history}
    assert edit(a, 1, ("0",), "ARCHIVE")
    a.save_state(tmp_path / "a")
    rebuilt = type(a).load_state(tmp_path / "a")
    assert rebuilt.recoverability(original) == 1
    assert tuple(original) == rebuilt.recover(0)
    assert rebuilt.recoverability({}) == 0


@pytest.mark.parametrize("self_loop", [False, True])
def test_cycle_p95_and_mass(self_loop):
    g, _ = api()
    n = 1024
    cycle = model(
        *[[str(i)] for i in range(n)],
        edges=[g.Edge(str(i), str((i + 1) % n)) for i in range(n)]
        + ([g.Edge(str(i), str(i)) for i in range(n)] if self_loop else []),
    )
    times = []
    for i in range(128):
        start = perf_counter_ns()
        hits = cycle.query(str(i), K)
        times.append((perf_counter_ns() - start) / 1e6)
        assert [h.atom_id for h in hits] == [str(i + j + 1) for j in range(K)]
    latency = np.percentile(times, 95)
    print("cycle_p95_ms", self_loop, latency)
    assert latency < 2
    assert max(cycle.calibrate("0").max_abs_errors) < 1e-9
