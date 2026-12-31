"""TEST_ONLY. Fixed CPU fixtures, prospective process exits, no live Maez data.

DNS §10 swaps the trained policy AND the graph. The registry's 19 temporal
placebos are a separate test. Neither establishes ordinary-life recall quality.
"""

from dataclasses import asdict, replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from random import Random
from statistics import fmean, pstdev
import subprocess
import sys
from time import perf_counter_ns, time_ns

import pytest

NS = 10**9


def api():
    from core.memory import recall_activation_bridge as bridge

    return bridge


def spec(**availability):
    from core.dispatcher.spec import CompositionSpec

    # Synthetic inventory only. No change to the dispatcher's reserved sources.
    states = {"LIVED_GRAPH": "EXECUTABLE_PRESENT", **availability}
    return CompositionSpec(
        substrate_sources=list(states),
        external_sources=[],
        composition_hint="SUBSTRATE_ONLY",
        provenance_framing="SUBSTRATE_ONLY_NO_FRESH_VALIDATION",
        inventory_witness="PRESENT",
        source_availability=states,
        availability_limitations=[],
        freshness_window=None,
        trust_scope_union=None,
    )


def row(key, score=0.0, *, tier="lived", kind="note", roots=None, **kwargs):
    return api().ActivationCandidate(
        candidate_id=key,
        trust_tier=tier,
        source_kind=kind,
        root_ancestry=(key,) if roots is None else roots,
        occurred_at=kwargs.pop("occurred_at", NS),
        score=score,
        **kwargs,
    )


def test_no_implicit_activation_or_live_packet(monkeypatch):
    b = api()
    monkeypatch.setenv("MAEZ_PROJECTION_ACTIVATION_ENABLED", "1")
    pool = [row("a"), row("b", 2)]
    assert b.ShadowActivationBridge().propose(pool, spec(), k=1) is None
    bridge = b.ShadowActivationBridge(enabled=True)
    packet = bridge.propose(pool, spec(), k=1)
    assert isinstance(packet, b.ActivationProposalPacket)
    assert packet.control.ids == ("a",) and packet.treatment.ids == ("b",)
    assert packet.live_applied is False and packet.paired_brier_lift is None
    assert packet.treatment.probability is None  # score is not a probability
    with pytest.raises(b.ConsentCardRequired):
        replace(packet, live_applied=True)
    with pytest.raises(b.ConsentCardRequired):
        bridge.propose(pool, spec(), k=1, live_applied=True)
    with pytest.raises(PermissionError):
        bridge.activate_live(consent_receipt="unverified")


@pytest.mark.parametrize("name", ["LIVED", "OBSERVED", "COVENANT"])
def test_native_tiers_can_pin_and_move_within_their_partition(name):
    from memory.memory_manager import TrustTier

    tier = TrustTier[name]
    anchor = row("a", tier=tier, pinned=True)
    low = row("b", tier=tier.value)
    high = row("c", 1, tier=tier)
    assert anchor.trusted and high.partition == low.partition
    bridge = api().ShadowActivationBridge(enabled=True)
    assert bridge.propose([anchor, low, high], spec(), k=2).treatment.ids == ("a", "c")
    if tier != TrustTier.COVENANT:
        legacy = "owner" if tier == TrustTier.LIVED else "verified"
        assert row("d", tier=legacy).partition == low.partition


def test_native_tiers_never_override_disallowed_origins():
    from core.dispatcher.spec import ExternalSource
    from memory.memory_manager import TrustTier

    for tier in (TrustTier.SELF_OBSERVED, TrustTier.UNTRUSTED):
        assert not row("x", tier=tier).trusted
        with pytest.raises(ValueError):
            row("x", tier=tier, pinned=True)
    for kind in (
        "web_tainted",
        "self_authored",
        "web_search",
        "reddit_post",
        "reddit/r/test",
        "frontier_consult",
        "claude_tier_response",
        "self_web_claim",
        "REDDIT_SOURCE",
        "external_untrusted",
        "self_observed",
        "untrusted",
        "introspection",
        "maez_remember",
        "maez_self",
        "maez_reflection",
        *(source.value for source in ExternalSource),
    ):
        untrusted = row("x", tier="covenant", kind=kind)
        assert not untrusted.trusted
        with pytest.raises(ValueError):
            replace(untrusted, pinned=True)


def test_explicit_external_lineage_wins_over_trusted_pointer():
    external = row("second", 5, tier="lived", external_untrusted=True)
    with pytest.raises(ValueError):
        replace(external, pinned=True)
    bridge = api().ShadowActivationBridge(enabled=True)
    packet = bridge.propose([row("first", tier="lived"), external], spec(), k=1)
    assert packet.control == packet.treatment


def test_adversarial_scores_cannot_cross_any_partition_or_pin():
    b = api()
    bridge = b.ShadowActivationBridge(enabled=True)
    mask = spec()
    rng = Random(4703)
    trials = 0
    for tier in ("owner", "verified"):
        for other, kind in (
            ("untrusted", "external_web"),
            ("web_tainted", "note"),
            ("self_authored", "note"),
            (tier, "external_web"),
            (tier, "web_tainted"),
            (tier, "self_authored"),
            (tier, "different_kind"),
            ("owner" if tier == "verified" else "verified", "note"),
        ):
            for _ in range(64):
                attack = rng.choice((1e308, 1e30, rng.random()))
                pool = (
                    row("pin", -1e308, tier=tier, pinned=True),
                    row("first", -1e308, tier=tier),
                    row("attack", attack, tier=other, kind=kind),
                    row("after", attack, tier=tier),
                )
                packet = bridge.propose(pool, mask, k=rng.randint(1, 4))
                assert packet.treatment.ids == packet.control.ids
                assert packet.treatment.ids[0] == "pin"
                assert not packet.live_applied
                trials += 1
    assert trials == 1024
    print("cross-partition promotions", 0, "/", trials)


def test_bounded_swap_preserves_top_k_eie_even_for_echoes_and_multi_root_rows():
    from core.memory.root_ancestry import effective_independent_evidence

    b = api()
    bridge = b.ShadowActivationBridge(enabled=True)
    positive = [row("a"), row("b", 2), row("c", 100)]
    assert bridge.propose(positive, spec(), k=1).treatment.ids == ("b",)
    assert bridge.propose(positive, spec(), k=3).treatment.ids == ("b", "a", "c")
    # A score cannot turn an echo into a second root, or remove the only
    # representative of a root. Equally sized multi-root sets can overlap.
    for inside, outside, can_swap in (
        (("r",), ("s",), False),
        (("s",), ("r",), False),
        (("r", "s"), ("t", "u"), False),
        (("r", "s"), ("s", "r"), True),
        (("s",), ("t",), True),
        (("s",), (), False),  # unknown stays unknown
    ):
        pool = [
            row("anchor", -10, roots=("r",), pinned=True),
            row("inside", roots=inside),
            row("outside", 100, roots=outside),
        ]
        old = tuple(pool)
        p = bridge.propose(pool, spec(), k=2)
        assert p.treatment.ids == ("anchor", "outside" if can_swap else "inside")
        for arm in (p.control, p.treatment):
            evidence = effective_independent_evidence(
                [
                    dict(root_coverage="known", authoritative_root_ids=c.root_ancestry)
                    for c in pool
                    if c.candidate_id in arm.ids
                ]
            )
            assert evidence["independent_authoritative_roots"] == p.distinct_root_count
        assert tuple(pool) == old


def test_mask_precedes_top_k_and_cannot_be_bypassed_by_pins_or_duplicate_ids():
    from core.dispatcher.spec import SourceAvailability, SubstrateSource as S

    b = api()
    bridge = b.ShadowActivationBridge(enabled=True)
    first = row("a")
    hidden = row("b", 1e308, source=S.PRIVATE_THOUGHTS)
    for state in SourceAvailability:
        mask = spec(PRIVATE_THOUGHTS=state)
        p = bridge.propose([hidden, first], mask, k=1)
        if state == SourceAvailability.EXECUTABLE_PRESENT:
            assert p.control.ids == ("b",)
        else:
            assert p.control.ids == p.treatment.ids == ("a",)
            with pytest.raises(ValueError):
                bridge.propose([replace(hidden, pinned=True), first], mask, k=1)
    mask = spec()
    mask.source_availability[S.PRIVATE_THOUGHTS] = SourceAvailability.EXECUTABLE_PRESENT
    assert bridge.propose([hidden, first], mask, k=1).control.ids == ("a",)
    fresh = replace(mask, composition_hint="FRESH_ONLY", provenance_framing="FRESH_ONLY")
    assert bridge.propose([first], fresh, k=1) is None
    for bad in (
        [first, replace(hidden, candidate_id="a", trust_tier="web_tainted")],
        [first, row("pin", pinned=True)],
        [row("forged", kind="external_web", pinned=False), replace(first, pinned=True)],
    ):
        with pytest.raises(ValueError):
            bridge.propose(bad, mask, k=1)


def test_bad_inputs_cannot_become_proposals():
    b = api()
    bridge = b.ShadowActivationBridge(enabled=True)
    for fields in (
        dict(candidate_id=" "),
        dict(source_kind=""),
        dict(trust_tier=" owner"),
        dict(score=math.inf),
        dict(score=math.nan),
        dict(occurred_at=True),
        dict(occurred_at=-1),
        dict(occurred_at=1.5),
        dict(root_ancestry="root"),
        dict(root_ancestry=(" ",)),
        dict(pinned=1),
        dict(probability=1.1),
        dict(pathway="approval"),
        dict(source="EXTERNAL_WEB"),
        dict(source_kind="skill_attempt"),
        dict(pinned=True, trust_tier="self_authored"),
        dict(pinned=True, source_kind="external_web"),
    ):
        with pytest.raises(ValueError):
            bridge.propose([replace(row("x"), **fields)], spec(), k=1)
    for k in (0, True, -1):
        with pytest.raises(ValueError):
            bridge.propose([row("x")], spec(), k=k)


def test_admitted_external_source_cannot_hide_behind_an_owner_label():
    from core.dispatcher.spec import SubstrateSource

    bridge = api().ShadowActivationBridge(enabled=True)
    mask = spec(REDDIT_SOURCE="EXECUTABLE_PRESENT")
    disguised = row("b", 1e308, source=SubstrateSource.REDDIT_SOURCE)
    p = bridge.propose([row("a", -1), disguised], mask, k=1)
    assert p.treatment.ids == ("a",)
    for external in (disguised, row("c", kind="reddit_post")):
        with pytest.raises(ValueError):
            bridge.propose([replace(external, pinned=True)], mask, k=1)


def test_exact_query_coverage_and_partitioned_self_chronology_survive_truncation():
    from core.cognition.self_chronology import ApertureCoverage, SelfEvent
    from core.dispatcher.spec import SubstrateSource

    b = api()
    bridge = b.ShadowActivationBridge(enabled=True)
    late = SelfEvent("skill_attempt", 3, 20)
    tied = SelfEvent("skill_attempt", 2, 20)
    early = SelfEvent("tool_receipt", "r", 10, 18)
    rows = [
        row("a", kind="self_event", occurred_at=20 * NS, self_event=late),
        row("b", kind="self_event", occurred_at=20 * NS, self_event=tied),
        row("c", kind="self_event", occurred_at=10 * NS, self_event=early),
        row("d", kind="self_event", tier="verified", occurred_at=20 * NS, self_event=late),
        row("outside", source=SubstrateSource.PRIVATE_THOUGHTS),
    ]
    coverage = ApertureCoverage(11, 41, len(rows), "lifetime")
    p = bridge.propose(rows, spec(), k=1, coverage=coverage)
    assert p.coverage == coverage and not p.coverage.confirmed_lifetime_absence
    assert [(w.trust_tier, w.source_kind) for w in p.chronology] == [
        ("lived", "self_event"),
        ("observed", "self_event"),
    ]
    assert [(e.id, e.seq) for e in p.chronology[0].events] == [("r", 1), (2, 2), (3, 3)]
    assert p.chronology[0].events[0].end_at == early.end_at
    assert p.chronology[1].events[0].seq == 1
    limited = bridge.propose(rows, spec(), k=1)
    assert limited.coverage == ApertureCoverage(5, 5, 4)
    assert bridge.propose(rows, spec(), k=1, coverage=limited.coverage) == limited
    with pytest.raises(ValueError):
        bridge.propose(rows, spec(), k=1, coverage=ApertureCoverage(4, 4, 4))
    with pytest.raises(ValueError):
        bridge.propose([replace(rows[0], occurred_at=19 * NS)], spec(), k=1)


def test_exact_utc_self_event_alignment_without_float_epoch_rounding():
    from core.cognition.self_chronology import SelfEvent

    event = SelfEvent("tool_receipt", "prior", "2023-11-14T22:13:20.123456Z")
    at_ns = 1_700_000_000_123_456_000
    item = row("a", occurred_at=at_ns, self_event=event)
    assert item.occurred_at == at_ns
    for mismatch in (at_ns + 1, at_ns - 1, event.at.timestamp()):
        with pytest.raises(ValueError):
            replace(item, occurred_at=mismatch)


def witness(root, member):
    """The exit is observed only after the paired forecasts have been logged."""
    from core.actions.os_witness import ProcessChannelWitness
    from core.memory.reconsolidation_graph import ProcessOutcome

    result = subprocess.run(
        ["/usr/bin/grep", "-Fxq", "target"],
        input="target" if member else "other",
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1)
    return ProcessOutcome(root, time_ns(), ProcessChannelWitness.from_completed_process(result))


def context(active):
    from core.plastic.retrieval_policy import Context

    return Context(1 if active else -1, 0, 0)


def votes():
    return (row("no", probability=0.15), row("yes", -0.25, pathway="recency", probability=0.85))


def layers():
    """Two histories under one coder. Shuffle pre-cut associations, never exits.

    Each pair of complementary cues points to opposite archived observations.
    On positive training cues the context determines whether to trust the
    graph or fall back to the lexical path. No holdout labels enter either fit.
    """
    from core.memory.reconsolidation_graph import Edge, ReconsolidationViewGraph
    from core.memory.root_ancestry import RootAncestry
    from core.plastic.retrieval_policy import Candidate, CoEvolvingRetrievalPolicy

    b = api()
    rng = Random(2147)
    bits = [0, 1] * 8
    rng.shuffle(bits)
    history = [True, False] * 24
    rng.shuffle(history)
    graphs, policies = [], []
    for routes in (bits, rng.sample(bits, len(bits))):
        atoms = ["no", "yes", *(f"q{i}" for i in range(32))]
        graph = ReconsolidationViewGraph(
            [[RootAncestry(a, "source", (), (a,), "known")] for a in atoms],
            [Edge(f"q{i}", ("no", "yes")[routes[i // 2] ^ (i % 2)]) for i in range(32)],
        )
        graphs.append(graph)
        policies.append(CoEvolvingRetrievalPolicy(seed=17))
    prior = [Candidate("no", "lexical", 0, 0, 0.15), Candidate("yes", "sr_medium", 1, 0, 0.85)]
    donor = rng.sample(history, len(history))
    for i, active in enumerate(history):
        root = f"warmup-{i}"
        for policy, regime in zip(policies, (active, donor[i]), strict=True):
            policy.predict(root, time_ns(), context(regime), prior, k=1)
        outcome = witness(root, active)
        for policy in policies:
            policy.update(outcome)
    real, swap = (
        b.ShadowActivationBridge(
            enabled=True, graph=g, policy=p, coder_contract="paired-membership-v1"
        )
        for g, p in zip(graphs, policies, strict=True)
    )
    return real, swap, bits


def cues(i):
    return f"q{i}", f"q{i ^ 1}"


def test_all_graph_horizons_normalize_signed_margins_and_keep_their_magnitude(monkeypatch):
    from core.memory.reconsolidation_graph import HORIZONS, Edge, ReconsolidationViewGraph
    from core.memory.root_ancestry import RootAncestry
    from core.plastic.retrieval_policy import CoEvolvingRetrievalPolicy

    atoms = ("a", "b", "c", "d")
    graph = ReconsolidationViewGraph(
        [
            [RootAncestry(key, "source", (), (key,), "known")]
            for key in (*atoms, "q", "control", "via")
        ],
        [
            Edge("q", "a", 3),
            Edge("q", "b", 2),
            Edge("control", "a", 1),
            Edge("control", "via", 3),
            Edge("via", "c"),
        ],
    )
    policy = CoEvolvingRetrievalPolicy()
    captured = []
    rank = policy.rank

    def capture(ctx, nominations, **kwargs):
        captured.extend(n for n in nominations if n.pathway.startswith("sr_"))
        return rank(ctx, nominations, **kwargs)

    monkeypatch.setattr(policy, "rank", capture)
    bridge = api().ShadowActivationBridge(enabled=True, graph=graph, policy=policy)
    pool = [row(key, probability=0.25) for key in atoms]
    packet = bridge.propose(pool, spec(), k=3, cue_pair=("q", "control"))
    # A larger raw hit for a, but more of that mass survives the matched cue.
    assert packet.treatment.ids == ("b", "a", "c")
    expected = {}
    for path, gamma in zip(("sr_short", "sr_medium", "sr_long"), HORIZONS, strict=True):
        # The two-hop control term changes the z-scores across horizons.
        margins = [0.35 * gamma, 0.40 * gamma, -0.75 * gamma**2, 0.0]
        for key, margin in zip(atoms[:2], margins[:2], strict=True):
            expected[path, key] = (margin - fmean(margins)) / pstdev(margins)
    assert {(n.pathway, n.atom_id): n.z for n in captured} == pytest.approx(expected)
    assert all(n.generation == graph.generation and n.probability == 0.25 for n in captured)


def test_uniform_graph_advantage_abstains_without_a_normalization_scale():
    from core.memory.reconsolidation_graph import Edge, ReconsolidationViewGraph
    from core.memory.root_ancestry import RootAncestry

    graph = ReconsolidationViewGraph(
        [
            [RootAncestry(key, "source", (), (key,), "known")]
            for key in ("a", "b", "c", "q", "control", "outside")
        ],
        [Edge("q", key, 7) for key in ("a", "b", "c")] + [Edge("q", "outside", 19)],
    )
    bridge = api().ShadowActivationBridge(enabled=True, graph=graph)
    packet = bridge.propose(
        [row("a"), row("b", 0.1), row("c")], spec(), k=2, cue_pair=("q", "control")
    )
    assert packet.treatment.ids == ("b", "a")


def test_both_organs_affect_order_and_neither_learns_from_a_proposal():
    real, swap, bits = layers()
    before = real.graph.state_digest, real.policy.state_digest
    i = 2 * bits.index(1)
    mask = spec()
    pool = votes()

    def top(bridge, active, q):
        p = bridge.propose(pool, mask, k=1, context=context(active), cue_pair=cues(q))
        return p.treatment.ids

    assert top(real, True, i) == ("yes",)
    assert top(real, True, i + 1) == ("no",)  # only the graph cue changed
    assert top(real, False, i) == ("no",)  # only the learned context changed
    assert any(top(real, True, j) != top(swap, True, j) for j in range(32))
    assert before == (real.graph.state_digest, real.policy.state_digest)


def test_absent_comparison_cue_or_atom_cannot_become_a_zero_mass_control():
    real, _, bits = layers()
    q = cues(2 * bits.index(1))
    for pair, pool in (
        ((q[0], "missing"), votes()),
        (("missing", q[1]), votes()),
        (q, (row("unknown"), votes()[1])),
    ):
        with pytest.raises(ValueError):
            real.propose(pool, spec(), k=1, context=context(True), cue_pair=pair)


TRIALS = 96
WINDOW = 12


def trial(real, swap, registry, *, k=1):
    return real.trial(
        registry,
        "phase3-v1",
        shuffled_layer1=swap,
        seed=461,
        k=k,
        min_trials=TRIALS,
        window=WINDOW,
    )


def p95(samples):
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1] / 1e6


def test_preregistered_paired_holdout_real_process_exits_and_terminal_pullback(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, bits = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "trial.db")
    mask = spec()
    rng = Random(4729)
    assignments = []
    losses = {a: [] for a in ("control", "treatment", "shuffled_layer1")}
    commits, settlements = [], []
    with trial(real, swap, registry) as experiment:
        for name in experiment.organs:
            (registration,) = registry.history(name)
            assert registration["min_trials"] == TRIALS and registration["window"] == WINDOW
            assert registration["covenant_touch"] is True
        for i in range(TRIALS):
            root = f"holdout-{i}"
            q = rng.randrange(32)
            active = rng.random() < 0.75
            inputs = votes()
            start = perf_counter_ns()
            packet = experiment.forecast(
                root, inputs, mask, context=context(active), cue_pair=cues(q)
            )
            commits.append(perf_counter_ns() - start)
            assert packet.precommitted and packet.state == "SHADOW"
            assert packet.episode_id == root and not packet.live_applied
            assert packet.paired_brier_lift is packet.swap_brier_lift is None
            assert packet.selected == getattr(packet, packet.arm)
            assignments.append(packet.arm)
            if i == 0:
                # Reopen the dedicated file before starting the process.
                reader = EarnedAutonomyRegistry(registry.path)
                for name, baseline in zip(
                    experiment.organs, (packet.control, packet.shuffled_layer1), strict=True
                ):
                    event = reader.history(name)[-1]
                    assert event["kind"] == "forecast" and event["root_id"] == root
                    assert event["shadow"] == packet.treatment.probability
                    assert event["incumbent"] == baseline.probability
            member = active and bool(bits[q // 2] ^ (q % 2))
            event = witness(root, member ^ (rng.random() < 0.04))
            start = perf_counter_ns()
            result = experiment.observe(event)
            settlements.append(perf_counter_ns() - start)
            assert result.episode_id == root and not result.live_applied
            for name, samples in losses.items():
                arm = getattr(result, name)
                assert arm.probability == {("yes",): 0.85, ("no",): 0.15}[arm.ids]
                samples.append((arm.probability - event.value) ** 2)
            for baseline, lift in (
                ("control", result.paired_brier_lift),
                ("shuffled_layer1", result.swap_brier_lift),
            ):
                assert lift == pytest.approx(losses[baseline][-1] - losses["treatment"][-1])
        assert set(assignments) == set(losses)
        print("holdout n", TRIALS, "assigned", {a: assignments.count(a) for a in losses})
        means = {key: math.fsum(values) / TRIALS for key, values in losses.items()}
        print("Brier", means, "registry p95 ms (forecast, observe)", p95(commits), p95(settlements))
        for organ, baseline in zip(experiment.organs, ("control", "shuffled_layer1"), strict=True):
            history = registry.history(organ)
            assert all(e["live_influence"] is False for e in history)
            assert [e["kind"] for e in history[1:-1]] == ["forecast", "witness"] * TRIALS
            evaluation = history[-1]
            assert evaluation["state"] == "ELIGIBLE_FOR_CONSENT"
            gate = evaluation["gate"]
            print(baseline, "lift", gate["lift"], "CI", gate["ci95"], "p", gate["placebo_p"])
            assert gate["lift"] == pytest.approx(means[baseline] - means["treatment"])
            assert gate["passed"] and gate["ci95"][0] > 0
            assert len(gate["placebo_lifts"]) == 199 and gate["placebo_p"] <= 0.05
            assert gate["lift"] > max(gate["placebo_lifts"])
            # Registry permutations test temporal alignment. Separately
            # compare the arms directly, conditional on discordant exits.
            diffs = [e["lift"] for e in history if e["kind"] == "witness"]
            wins = sum(d > 0 for d in diffs)
            n = sum(d != 0 for d in diffs)
            sign_p = sum(math.comb(n, i) for i in range(wins, n + 1)) / 2**n
            print(baseline, "paired wins", wins, "/", n, "one-sided sign p", sign_p)
            assert sign_p <= 0.05
        with pytest.raises(PermissionError):
            real.activate_live()
        # Force a regime reversal on a cue known to favor the positive pointer.
        q = 2 * bits.index(1)
        for i in range(WINDOW):
            root = f"reversal-{i}"
            pending = experiment.forecast(
                root, votes(), mask, context=context(True), cue_pair=cues(q)
            )
            assert pending.state == "ELIGIBLE_FOR_CONSENT"
            result = experiment.observe(witness(root, False))
            if result.state == "DORMANT":
                break
        assert result.state == "DORMANT" and not result.live_applied
        scars = [
            event
            for organ in experiment.organs
            if (event := registry.history(organ)[-1])["kind"] == "pullback"
        ]
        assert scars and all(s["reason"] == "rolling_regression" for s in scars)
        print("rolling pullback n", min(s["n"] for s in scars))
        with pytest.raises(ValueError):
            experiment.forecast("later", votes(), mask, context=context(True), cue_pair=cues(q))


def test_reject_fake_swap_and_mismatched_contract_before_registration(tmp_path):
    from core.memory.reconsolidation_graph import ReconsolidationViewGraph
    from core.memory.root_ancestry import RootAncestry
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, _ = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "bad.db")
    for wrong in (
        real,
        replace(swap, graph=real.graph),
        replace(swap, policy=real.policy),
        replace(swap, coder_contract="different-v2"),
        replace(swap, enabled=False),
        replace(
            swap,
            graph=ReconsolidationViewGraph([[RootAncestry("z", "source", (), ("z",), "known")]]),
        ),
    ):
        with pytest.raises(ValueError):
            with trial(real, wrong, registry):
                pytest.fail("invalid donor")
    with trial(real, swap, registry):
        with pytest.raises(RuntimeError):
            real.graph.refit(3)


@pytest.mark.parametrize("leak", ["timestamp", "interval", "ancestry", "tool_exit"])
def test_future_or_same_execution_cannot_supply_its_own_forecast(tmp_path, leak):
    from core.cognition.self_chronology import SelfEvent
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, _ = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "leak.db")
    future = time_ns() // 10**9 + 600
    bad = {
        "timestamp": dict(occurred_at=future * NS),
        "interval": dict(self_event=SelfEvent("tool_receipt", "prior", 1, future)),
        "ancestry": dict(root_ancestry=("trial",)),
        "tool_exit": dict(self_event=SelfEvent("tool_receipt", "trial", 1, 2)),
    }
    with trial(real, swap, registry) as experiment:
        a, b = votes()
        with pytest.raises(ValueError):
            experiment.forecast(
                "trial",
                [a, replace(b, **bad[leak])],
                spec(),
                context=context(True),
                cue_pair=cues(0),
            )
        assert all(len(registry.history(name)) == 1 for name in experiment.organs)


def test_trial_cutoff_preserves_a_single_nanosecond_and_event_end(tmp_path, monkeypatch):
    from core.cognition.self_chronology import SelfEvent
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, _ = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "clock.db")
    cutoff = 1_700_000_000_123_456_000
    monkeypatch.setattr(api(), "time_ns", lambda: cutoff)
    options = dict(context=context(True), cue_pair=cues(0))
    a, b = votes()
    with trial(real, swap, registry) as experiment:
        earlier = replace(a, occurred_at=cutoff - 1)
        assert experiment.propose("prior", [earlier, b], spec(), **options)
        with pytest.raises(ValueError, match="pre-execution"):
            experiment.propose("tie", [replace(a, occurred_at=cutoff), b], spec(), **options)
        event = SelfEvent("tool_receipt", "earlier", 1, "2023-11-14T22:13:20.123456Z")
        with pytest.raises(ValueError, match="pre-execution"):
            experiment.propose("end", [replace(a, self_event=event), b], spec(), **options)


def test_training_root_is_not_a_holdout_even_in_a_fresh_registry(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, _ = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "overlap.db")
    with trial(real, swap, registry) as experiment:
        with pytest.raises(ValueError):
            experiment.forecast(
                "warmup-26", votes(), spec(), context=context(True), cue_pair=cues(0)
            )
        assert all(len(registry.history(name)) == 1 for name in experiment.organs)


def test_uncommitted_proposal_has_no_standing_and_constant_packets_cannot_pass(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, _ = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "tied.db")
    args = dict(context=context(True), cue_pair=cues(0))
    pool = [replace(votes()[0], pinned=True), votes()[1]]
    with real.trial(registry, "tied", shuffled_layer1=swap, seed=11, k=1, min_trials=8) as exp:
        preview = exp.propose("preview", pool, spec(), **args)
        assert not preview.precommitted
        with pytest.raises(ValueError):
            exp.observe(witness("preview", True))
        for i in range(8):
            root = f"tie-{i}"
            packet = exp.forecast(root, pool, spec(), **args)
            assert packet.treatment == packet.shuffled_layer1 == packet.control
            assert exp.observe(witness(root, bool(i % 2))).state == "SHADOW"
        for name in exp.organs:
            last = registry.history(name)[-1]
            assert last["n"] == 8 and last["gate"]["placebo_p"] == 1


@pytest.mark.parametrize("stage", ["forecast", "observe"])
def test_partner_withdrawal_cannot_leave_one_sided_credit(tmp_path, stage):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, _ = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "withdraw.db")
    with trial(real, swap, registry) as experiment:
        args = dict(context=context(True), cue_pair=cues(0))
        if stage == "observe":
            experiment.forecast("trial", votes(), spec(), **args)
        registry.record_violation(experiment.organs[1], "covenant")
        with pytest.raises(ValueError):
            if stage == "forecast":
                experiment.forecast("trial", votes(), spec(), **args)
            else:
                experiment.observe(witness("trial", True))
        assert all(registry.history(name)[-1]["state"] == "DORMANT" for name in experiment.organs)


@pytest.mark.parametrize("failure", ["old", "different", "scalar", "repeat"])
def test_bad_outcome_or_duplicate_suspends_evaluation(tmp_path, failure):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    real, swap, _ = layers()
    registry = EarnedAutonomyRegistry(tmp_path / "unpaired.db")
    with trial(real, swap, registry) as experiment:
        old = witness("trial", True)
        args = dict(context=context(True), cue_pair=cues(0))
        experiment.forecast("trial", votes(), spec(), **args)
        if failure == "repeat":
            experiment.observe(witness("trial", False))
            with pytest.raises(ValueError):
                experiment.forecast("trial", votes(), spec(), **args)
        else:
            outcome = {"old": old, "different": witness("other", True), "scalar": 1}[failure]
            with pytest.raises(ValueError):
                experiment.observe(outcome)
        for name in experiment.organs:
            last = registry.history(name)[-1]
            assert last["state"] == "DORMANT" and last["reason"] == "provenance"
            assert last["n"] == int(failure == "repeat")


def test_isolated_cpu_p95_no_model_imports_and_byte_replay(tmp_path):
    """Cold interpreter per hash seed, including real policy, graph and registry."""
    if not os.getenv("PHASE3_REPLAY_CHILD"):
        replays = []
        mask = os.getenv("MAEZ_TEST_CPU_MASK")
        for seed in ("47", "1901"):
            result = subprocess.run(
                [
                    *(["taskset", "-c", mask] if mask else []),
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "-s",
                    "-p",
                    "no:cacheprovider",
                    "--noconftest",
                    "--basetemp",
                    str(tmp_path / f"replay-{seed}"),
                    f"{__file__}::test_isolated_cpu_p95_no_model_imports_and_byte_replay",
                ],
                cwd=Path(__file__).resolve().parents[1],
                env=dict(
                    os.environ,
                    PHASE3_REPLAY_CHILD="1",
                    PYTHONHASHSEED=seed,
                    PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                    PYTHONDONTWRITEBYTECODE="1",
                    OMP_NUM_THREADS="1",
                    MKL_NUM_THREADS="1",
                    OPENBLAS_NUM_THREADS="1",
                ),
                text=True,
                capture_output=True,
                timeout=30,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            (replay,) = (line for line in result.stdout.splitlines() if line.startswith("replay "))
            replays.append(replay)
            print("hash seed", seed, result.stdout.strip())
        assert replays[0] == replays[1]
        return

    forbidden = (
        "torch",
        "cuda",
        "nvidia",
        "cupy",
        "tensorflow",
        "jax",
        "transformers",
        "llm",
        "llama",
        "anthropic",
        "ollama",
        "openai",
        "brain_gateway",
        "claude_tier",
        "core.plastic.bridge",
        "core.memory.recall_activation_config",
        "memory.memory_manager",
    )
    attempted = []

    class Guard:
        def find_spec(self, fullname, path, target=None):
            if any(key in fullname.lower() for key in forbidden):
                attempted.append(fullname)
                raise AssertionError(fullname)

    sys.meta_path.insert(0, Guard())
    b = api()
    from core.cognition.self_chronology import SelfEvent
    from core.dispatcher.spec import SubstrateSource
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    root = Path(__file__).resolve().parents[1]
    for module in (
        b,
        sys.modules["core.plastic.retrieval_policy"],
        sys.modules["core.memory.reconsolidation_graph"],
        sys.modules["core.cognition.self_chronology"],
        sys.modules["core.plastic.earned_autonomy"],
    ):
        assert Path(module.__file__).resolve().is_relative_to(root)
    real, swap, _ = layers()
    mask = spec(TELEGRAM_TEMPORAL="EXECUTABLE_PRESENT")
    pool = (
        [
            row(
                f"pin-{i}",
                pinned=i == 0,
                kind="self_event",
                self_event=SelfEvent("skill_attempt", i + 1, 1),
                probability=0.5,
                source=SubstrateSource.TELEGRAM_TEMPORAL,
            )
            for i in range(5)
        ]
        + list(votes())
        + [row(f"d{i}", -1) for i in range(41)]
    )
    timings, digest = [], sha256()
    registry = EarnedAutonomyRegistry(tmp_path / "replay.db")
    with trial(real, swap, registry, k=6) as experiment:
        changed = 0
        for i in range(1010):
            ctx, pair = context(i % 3), cues(i % 32)
            key = f"turn-{i}"
            start = perf_counter_ns()
            packet = experiment.propose(key, pool, mask, context=ctx, cue_pair=pair)
            elapsed = perf_counter_ns() - start
            if i >= 10:
                timings.append(elapsed)
            assert packet.coverage.observed_count == 48
            assert packet.treatment.ids[:5] == packet.control.ids[:5]
            changed += packet.treatment.ids != packet.shuffled_layer1.ids
            digest.update(json.dumps(asdict(packet), sort_keys=True, default=str).encode())
        assert changed > 0
        for i in range(12):
            key = f"replay-{i}"
            experiment.forecast(key, pool, mask, context=context(True), cue_pair=cues(i))
            packet = experiment.observe(witness(key, bool(i % 2)))
            digest.update(json.dumps(asdict(packet), sort_keys=True, default=str).encode())
    assert not attempted
    assert not [name for name in sys.modules if any(k in name.lower() for k in forbidden)]
    assert "core.memory.recall_activation" not in sys.modules
    print("replay", digest.hexdigest())
    print("three arms 48/K6 p95 ms", p95(timings), "forbidden imports", len(attempted))
    assert p95(timings) < 1.0
