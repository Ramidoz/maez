"""Offline, synthetic Leap 4 experiments. No Maez store, owner data or live control."""

from contextlib import closing
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
from time import perf_counter_ns, time_ns

import pytest


def witness(root, needle, lines, at=None):
    """The measured endpoint is a real process exit, never a submitted reward."""
    from core.actions.os_witness import ProcessChannelWitness
    from core.memory.reconsolidation_graph import ProcessOutcome

    result = subprocess.run(
        ["/usr/bin/grep", "-Fxq", "--", needle], input="\n".join(lines), text=True, check=False
    )
    assert result.returncode in (0, 1)
    channel = ProcessChannelWitness.from_completed_process(result)
    return ProcessOutcome(root, time_ns() if at is None else at, channel)


def trace(root, ids, probabilities, *, cue="a", lines=("a",)):
    from core.plastic.selectionist_sleep import ReplayTrace

    return ReplayTrace(
        situation=cue,
        recalled_ids=tuple(ids),
        probabilities=tuple(probabilities),
        root_id=root,
        predicted_at=1,
        outcome=witness(root, cue, lines, at=2),
    )


def test_real_counterfactual_and_seal():
    from core.plastic.selectionist_sleep import SleepSnapshot, renormalize

    weights = dict(a=1.0, b=3.0, pin=2.0, retired=1.0, unknown=0.7)
    episodes = [
        trace("1", ["a", "b"], [0.9, 0.3]),
        trace("2", ["pin"], [0.0]),
        trace("3", ["retired"], [1.0]),
    ]
    snapshot = SleepSnapshot(
        weights, episodes, identity_anchors={"pin"}, superseded={"pin", "retired"}
    )
    weights.clear()
    episodes.clear()
    result = renormalize(snapshot, seed=37)
    # p(full) = .45, p(-a) = .3, p(-b) = .9. Singleton ablation abstains at .5.
    assert result.resonance == pytest.approx(
        {
            "a": 0.7**2 - 0.55**2,
            "b": 0.1**2 - 0.55**2,
            "pin": -0.75,
            "retired": 0.25,
        }
    )
    assert result.weights["a"] == 1
    assert result.weights["pin"] == 2
    assert result.weights["unknown"] == 0.7  # no evidence is distinct from zero lift
    assert result.weights["b"] == 3 and 0 < result.weights["retired"] < 1
    assert result.receipt.suppressed_count == 1
    assert result.receipt.identity_anchors_preserved == 1
    assert len(bytes.fromhex(result.receipt.replay_digest)) == 32
    assert result == renormalize(snapshot, seed=37)
    assert result.receipt.replay_digest != renormalize(snapshot, seed=38).receipt.replay_digest
    changed = replace(snapshot, weights=dict(snapshot.weights, unknown=0.8))
    assert renormalize(changed, seed=37).receipt.replay_digest != result.receipt.replay_digest
    reordered = replace(snapshot, weights=dict(reversed(snapshot.weights.items())))
    assert renormalize(reordered, seed=37) == result
    with pytest.raises(FrozenInstanceError):
        result.receipt.preempted = True
    with pytest.raises(TypeError):
        result.weights["b"] = 4
    with pytest.raises(TypeError):
        snapshot.weights["pin"] = 0


def test_neutral_votes_and_one_off_coincidences_keep_their_weight():
    from core.plastic.selectionist_sleep import SleepSnapshot, renormalize

    episodes = [trace("one", ["a", "b"], [0.8, 0.8]), trace("two", ["c"], [0.5])]
    snapshot = SleepSnapshot(dict(a=1, b=1, c=1), episodes, identity_anchors=set())
    result = renormalize(snapshot)
    assert result.resonance == pytest.approx(dict(a=0, b=0, c=0))
    assert result.weights == snapshot.weights and result.receipt.suppressed_count == 0
    repeated = episodes + [trace("three", ["a", "b"], [0.8, 0.8]), trace("four", ["c"], [0.5])]
    result = renormalize(replace(snapshot, traces=repeated))
    assert result.weights["a"] == result.weights["c"] == 1
    assert 0 < result.weights["b"] < 0.1


def test_policy_binds_snapshot_and_replay_even_when_weights_agree():
    from core.plastic.selectionist_sleep import RenormalizationPolicy, SleepSnapshot, renormalize

    rows = [trace(str(i), ["m"], [0.25]) for i in range(3)]
    # Brier lift is exactly .25 - .75**2 = -.3125 per exposure.
    policy = RenormalizationPolicy(decay_factor=0.6, min_exposures=3, margin=0.25)
    snapshot = SleepSnapshot({"m": 2}, rows, set(), policy=policy)
    result = renormalize(snapshot)
    assert result.weights["m"] == 1.2
    assert result.receipt.policy == policy
    assert result.receipt.snapshot_digest == snapshot.snapshot_digest
    assert renormalize(replace(snapshot, traces=rows[:2])).weights["m"] == 2
    assert renormalize(snapshot, policy=replace(policy, margin=0.3125)).weights["m"] == 2
    other = replace(policy, min_exposures=2)
    changed = renormalize(snapshot, policy=other)
    assert changed == renormalize(replace(snapshot, policy=other))
    assert result.weights == changed.weights
    assert result.receipt.procedure != changed.receipt.procedure
    assert result.receipt.snapshot_digest != changed.receipt.snapshot_digest
    assert result.receipt.replay_digest != changed.receipt.replay_digest
    stopped = renormalize(snapshot, policy=other, should_preempt=lambda: True)
    assert stopped.receipt.policy == other and stopped.receipt.preempted
    assert stopped.receipt.snapshot_digest == changed.receipt.snapshot_digest
    for kwargs in (
        dict(decay_factor=0),
        dict(decay_factor=1.1),
        dict(decay_factor=math.nan),
        dict(min_exposures=True),
        dict(min_exposures=0),
        dict(margin=-0.1),
        dict(margin=math.inf),
    ):
        with pytest.raises(ValueError):
            RenormalizationPolicy(**kwargs)


def test_ablation_handles_nonintegral_twins_and_unequal_scales():
    from core.plastic.selectionist_sleep import SleepSnapshot, renormalize

    # Removing every substitute leaves no votes, even when float addition
    # would leave a residual (0.1 + 0.2 + 0.3 differs from the rounded sum).
    twins = {"a": 0.1, "b": 0.2, "c": 0.3}
    for keys in (tuple(twins), tuple(reversed(twins))):
        rows = [trace(root, keys, [1, 1, 1]) for root in ("same", "again")]
        result = renormalize(SleepSnapshot(twins, rows, identity_anchors=set()))
        assert result.weights["c"] == 0.3 and result.receipt.suppressed_count == 2

    # The small but perfect remaining vote must not disappear in subtraction.
    rows = [trace(root, ["a", "b"], [0.75, 1]) for root in ("scale", "again")]
    result = renormalize(SleepSnapshot(dict(a=1, b=1e-16), rows, identity_anchors=set()))
    assert result.resonance["a"] == pytest.approx(-0.0625)
    assert result.weights["a"] < 1
    assert result.weights["b"] == 1e-16
    result = renormalize(SleepSnapshot(dict(a=1e308, b=1e308), rows, identity_anchors=set()))
    assert all(math.isfinite(score) for score in result.resonance.values())


def test_replay_detaches_process_output_and_follows_actual_exit():
    from core.plastic.selectionist_sleep import SleepSnapshot, renormalize

    for lines, useful in [(["a"], "yes"), (["b"], "no")]:
        rows = [trace(root, ["yes", "no"], [0.9, 0.1], lines=lines) for root in ("x", "y")]
        snapshot = SleepSnapshot(dict(yes=1, no=1), rows, identity_anchors=set())
        assert not hasattr(snapshot.traces[0], "outcome")
        result = renormalize(snapshot)
        assert [k for k, w in result.weights.items() if w == 1] == [useful]


def test_strictly_positive_floor_never_counts_an_unchanged_weight():
    from core.plastic.selectionist_sleep import SleepSnapshot, renormalize

    tiny = math.ulp(0.0)
    snapshot = SleepSnapshot(dict(old=tiny), [], identity_anchors=set(), superseded={"old"})
    result = renormalize(snapshot)
    assert result.weights["old"] == tiny
    assert result.receipt.suppressed_count == 0
    assert result.receipt.distractor_suppression_ratio == 0


def test_small_positive_lift_survives_cancellation_across_replay():
    from core.plastic.selectionist_sleep import SleepSnapshot, renormalize

    rows = [trace(str(i), ["a"], [p]) for i, p in enumerate([1, 1, 1, 1e-18])]
    snapshot = SleepSnapshot({"a": 1.0}, rows, identity_anchors=set())
    result = renormalize(snapshot)
    assert result.resonance["a"] > 0 and result.weights["a"] == 1


def test_refuse_ambiguous_or_unwitnessed_replay():
    from core.plastic.selectionist_sleep import ReplayTrace, SleepSnapshot

    args = dict(
        situation="a",
        recalled_ids=("m",),
        probabilities=(0.5,),
        root_id="r",
        predicted_at=1,
        outcome=witness("r", "a", ["a"], at=2),
    )
    good = ReplayTrace(**args)
    for change in (
        dict(root_id="unrelated"),
        dict(predicted_at=2),
        dict(outcome=True),
        dict(probabilities=(math.nan,)),
        dict(probabilities=()),
        dict(recalled_ids=("m", "m"), probabilities=(0.2, 0.1)),
    ):
        with pytest.raises(ValueError):
            SleepSnapshot({"m": 1}, [ReplayTrace(**(args | change))], identity_anchors=set())
    for weights, episodes, pins in (
        ({"m": 1}, [good, good], set()),
        ({"wrong": 1}, [good], set()),
        ({"m": 1}, [good], {"unknown"}),
        ({"m": -1}, [], set()),
        ({"m": math.inf}, [], set()),
    ):
        with pytest.raises(ValueError):
            SleepSnapshot(weights, episodes, identity_anchors=pins)


def _archive_digest(rows):
    return sha256(repr(sorted(rows.items())).encode()).hexdigest()


@pytest.fixture(scope="module")
def archive():
    """500 stable associations plus ten noisy near-duplicates per association.

    Two earlier presence checks per association. A stable record discriminates
    the two situations. Stale records make the same uncertain forecast in both.
    All 5,000 distractors participate, none is labelled for the algorithm.
    """
    from core.plastic.selectionist_sleep import SleepSnapshot

    rng = random.Random(417)
    raw, weights, episodes, targets = {}, {}, [], []
    for topic in range(500):
        item, place = f"item{topic // 2}", f"shelf{topic % 2}"
        keys = [f"{rng.getrandbits(96):024x}" for _ in range(11)]
        targets.append(keys[0])
        votes = [rng.uniform(0.38, 0.62) for _ in keys[1:]]
        for i, key in enumerate(keys):
            # Repeated observations have the same cue words, different payloads.
            raw[key] = (item, place, f"box{topic if i == 0 else rng.randrange(500)}")
            weights[key] = rng.uniform(0.65, 1.2)
        order = list(range(len(keys)))
        rng.shuffle(order)
        for cue in (raw[keys[0]][2], f"box{(topic + 1) % 500}"):
            prior = 0.85 if cue == raw[keys[0]][2] else 0.15
            packet = [prior, *votes]
            episodes.append(
                trace(
                    f"{topic}-{cue}",
                    [keys[j] for j in order],
                    [packet[j] for j in order],
                    cue=cue,
                    lines=[f"box{topic}"],
                )
            )
    pins = set(targets[::25])
    return raw, targets, SleepSnapshot(weights, episodes, identity_anchors=pins)


def _discrimination(raw, targets, weights):
    """Held-out item/location cues versus the paired other shelf at the same k=1."""
    from core.learning.recognition import delta

    by_item = {}
    for key in weights:
        by_item.setdefault(raw[key][0], []).append(key)

    def retrieve(cue):
        words = set(cue.split())
        pool = by_item[cue.split()[-3]]
        return max(pool, key=lambda k: weights[k] * len(words.intersection(raw[k])))

    hits = controls = 0
    for i, target in enumerate(targets):
        prompt = f"where did I put item{i // 2} on shelf"
        hits += retrieve(prompt + str(i % 2)) == target
        controls += retrieve(prompt + str(1 - i % 2)) == target
    return hits, controls, delta(real_hits=hits, control_hits=controls, n=len(targets))


def test_tenfold_archive_stress(archive):
    from core.plastic.selectionist_sleep import renormalize

    raw, targets, snapshot = archive
    before = _archive_digest(raw)
    weights = dict(snapshot.weights)
    clean = _discrimination(raw, targets, {k: weights[k] for k in targets})
    noisy = _discrimination(raw, targets, weights)
    result = renormalize(snapshot, seed=91)
    receipt = result.receipt
    slept = _discrimination(raw, targets, result.weights)
    noise = weights.keys() - set(targets)
    old = math.fsum(weights[k] for k in noise)
    new = math.fsum(result.weights[k] for k in noise)
    print(
        "10x clean/noisy/slept (hits, controls, delta)",
        clean,
        noisy,
        slept,
        "noise mass",
        old,
        new,
        "receipt",
        receipt,
    )
    assert len(noise) == 5000 and len(raw) == receipt.archive_size == 5500
    assert before == _archive_digest(raw)
    assert raw.keys() == weights.keys() == result.weights.keys() == result.resonance.keys()
    assert snapshot.weights == weights and not receipt.preempted
    assert receipt.identity_anchors_preserved == len(snapshot.identity_anchors) == 20
    assert all(weights[k] == result.weights[k] for k in snapshot.identity_anchors)
    assert clean[2] >= 0.95 and noisy[2] < 0.2 and slept[2] >= clean[2]
    assert new < old * 0.05
    assert receipt.distractor_suppression_ratio == pytest.approx(1 - new / old)
    assert renormalize(snapshot, seed=91) == result


def test_mid_sleep_and_prepublication_preemption(archive):
    from core.plastic.selectionist_sleep import renormalize

    raw, _, snapshot = archive
    before = _archive_digest(raw)
    original = dict(snapshot.weights)
    calls = 0
    requested = 0
    trigger = math.inf

    def poll():
        nonlocal calls, requested
        calls += 1
        if calls == trigger:
            requested = perf_counter_ns()
            return True
        return False

    full = renormalize(snapshot, should_preempt=poll)
    total = calls
    assert total > 1000
    for trigger in (total // 2, total):
        calls = 0
        result = renormalize(snapshot, should_preempt=poll)
        elapsed = perf_counter_ns() - requested
        print("preemption poll", trigger, "of", total, "return ns", elapsed)
        assert calls == trigger and elapsed < 1_000_000
        assert result.receipt.preempted and result.receipt.suppressed_count == 0
        assert result.weights == snapshot.weights == original and not result.resonance
        assert before == _archive_digest(raw)
    assert renormalize(snapshot) == full


def _trial(registry, organ, index, p, present, *, incumbent=0.5):
    root = f"{organ}-{index}"
    ticket = registry.forecast(organ, root, incumbent=incumbent, shadow=p)
    assert ticket["kind"] == "forecast"
    result = witness(root, "present", ["present"] if present else ["absent"])
    return registry.observe(organ, result)


def _series(registry, organ, n, *, error=0.0):
    rng = random.Random(561)
    for i in range(n):
        signal = rng.getrandbits(1)
        root = f"{organ}-{i}"
        registry.forecast(organ, root, incumbent=0.5, shadow=0.85 if signal else 0.15)
        # Draw the independent error only after committing both forecasts.
        present = signal ^ (rng.random() < error)
        yield registry.observe(organ, witness(root, "yes", ["yes"] if present else ["no"]))


def test_earned_autonomy_lifecycle(tmp_path):
    from core.learning.recognition import holm_bonferroni, paired_bootstrap_ci
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    path = tmp_path / "shadow.db"
    registry = EarnedAutonomyRegistry(path)
    organ = "recall_ranker"
    registry.register(organ, covenant_touch=True, window=24)
    trials = list(_series(registry, organ, 200, error=0.1))
    assert all(r["state"] == "SHADOW" for r in trials[:-1])
    decision = trials[-1]
    assert decision["state"] == "ELIGIBLE_FOR_CONSENT"
    assert decision["n"] == 200 and decision["violations"] == 0
    gate = decision["gate"]
    print("superior", decision["n"], decision["state"], gate)
    assert gate["passed"] and gate["lift"] > 0.1
    assert gate["ci95"][0] > 0
    history = registry.history(organ)
    paired = [e["lift"] for e in history if e["kind"] == "witness"]
    assert len(paired) == 200
    assert gate["lift"] == pytest.approx(math.fsum(paired) / len(paired))
    assert len(gate["placebo_lifts"]) == 199 and gate["placebo_p"] == 0.005
    assert holm_bonferroni({organ: gate["placebo_p"], "other": 0.5})[organ]
    assert gate["ci95"] == pytest.approx(paired_bootstrap_ci(paired, seed=20260910))
    assert max(gate["placebo_lifts"]) < gate["lift"]
    for card in (None, "self-approved"):
        with pytest.raises(PermissionError):
            registry.activate(organ, consent_receipt=card)
    assert EarnedAutonomyRegistry(path).history(organ) == history

    # The adverse window must win over a strong lifetime average, at the
    # first full rolling window whose upper confidence limit is below zero.
    for i in range(200, 224):
        status = _trial(registry, organ, i, 0.99, False)
        paired.append(0.25 - 0.99**2)
        ci = paired_bootstrap_ci(paired[-24:], resamples=2000, alpha=0.01, seed=20260910)
        if ci[1] < 0:
            assert status["state"] == "DORMANT"
            break
        assert status["state"] == "ELIGIBLE_FOR_CONSENT"
    assert status["kind"] == "pullback" and status["reason"] == "rolling_regression"
    assert status["rolling"]["ci"] == pytest.approx(ci)
    assert status["rolling"]["ci95"] == pytest.approx(
        paired_bootstrap_ci(paired[-24:], resamples=2000, alpha=0.05, seed=20260910)
    )
    assert status["n"] == len(paired) and math.fsum(paired) > 0
    print("pullback after", status["n"] - 200, "adverse trials", status["rolling"])
    cold = EarnedAutonomyRegistry(path)
    assert cold.history(organ)[: len(history)] == history
    assert cold.history(organ)[-1] == status
    assert all(e["live_influence"] is False for e in cold.history(organ))
    with pytest.raises(ValueError):
        cold.register(organ, covenant_touch=False)
    with pytest.raises(ValueError):
        cold.forecast(organ, "again", incumbent=0.5, shadow=1.0)


def test_registration_freezes_statistics_and_adaptive_block_width(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "frozen.db")
    registration = registry.register("default")
    assert registration["kind"] == "registration"
    assert registration["n_placebos"] == 199
    assert registration["alpha"] == 0.05 and registration["bootstrap_resamples"] == 10000
    assert registration["rolling_alpha"] == 0.01 and registration["rolling_resamples"] == 2000
    assert registration["block_width"] is None and registration["effective_block_width"] == 6
    assert registration["seed"] == 20260910
    for invalid in (
        dict(alpha=0),
        dict(alpha=1),
        dict(rolling_alpha=math.nan),
        dict(rolling_alpha=True),
        dict(block_width=0),
        dict(block_width=100),
        dict(min_trials=11, block_width=3),
        dict(n_placebos=18),
        dict(n_placebos=20.0),
        dict(bootstrap_resamples=False),
        dict(rolling_resamples=-1),
        dict(seed=True),
    ):
        with pytest.raises(ValueError):
            registry.register("invalid", **invalid)
    assert not registry.history("invalid")


def test_unconfigured_history_stays_readable_without_new_forecasts(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "legacy.db")
    old = dict(
        organ="legacy",
        kind="registration",
        previous="",
        recorded_at_ns=1,
        state="SHADOW",
        n=0,
        violations=0,
        live_influence=False,
        covenant_touch=True,
        min_trials=200,
        window=32,
    )
    payload = json.dumps(old, sort_keys=True, separators=(",", ":"))
    mark = sha256(payload.encode()).hexdigest()
    with closing(sqlite3.connect(registry.path)) as db, db:
        db.execute(
            "INSERT INTO autonomy_events(payload,receipt_sha256) VALUES(?,?)", (payload, mark)
        )
    with pytest.raises(ValueError, match="registration"):
        registry.forecast("legacy", "root", incumbent=0.5, shadow=1.0)
    assert registry.history("legacy") == (dict(old, receipt_sha256=mark),)
    assert registry.record_violation("legacy", "provenance")["state"] == "DORMANT"


def test_partial_block_cannot_shift_the_phase_of_periodic_forecasts(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "tail.db")
    registry.register("periodic")
    for i in range(200):
        phase = i % 6 == 1
        result = _trial(registry, "periodic", i, float(phase), phase)
    assert result["gate"]["placebo_p"] == 1
    assert result["state"] == "SHADOW"


def test_reopen_uses_preregistered_controls_and_both_intervals(tmp_path):
    from core.learning.recognition import paired_bootstrap_ci
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    path = tmp_path / "registered.db"
    config = dict(
        n_placebos=19,
        alpha=0.04,
        block_width=2,
        bootstrap_resamples=317,
        rolling_alpha=0.2,
        rolling_resamples=113,
        seed=700,
    )
    initial = EarnedAutonomyRegistry(path).register("small", min_trials=40, window=10, **config)
    assert all(initial[k] == v for k, v in config.items())
    initial.update(alpha=1, seed=0)
    registry = EarnedAutonomyRegistry(path)
    decision = list(_series(registry, "small", 40, error=0.1))[-1]
    history = registry.history("small")
    assert all(history[0][k] == v for k, v in config.items())
    pairs = [e for e in history if e["kind"] == "witness"]
    lifts = [p["lift"] for p in pairs]
    gate = decision["gate"]
    assert gate["ci"] == pytest.approx(
        paired_bootstrap_ci(lifts, alpha=0.04, resamples=317, seed=700)
    )
    assert gate["ci95"] == pytest.approx(
        paired_bootstrap_ci(lifts, alpha=0.05, resamples=317, seed=700)
    )
    assert gate["ci"][0] > 0 and gate["placebo_p"] == 0.05
    assert not gate["passed"] and decision["state"] == "SHADOW"
    # Reproduce the first control independently with the registered width and seed.
    blocks = [pairs[i : i + 2] for i in range(0, len(pairs), 2)]
    random.Random(700).shuffle(blocks)
    losses = [
        (q["shadow"] - p["truth"]) ** 2
        for q, p in zip((q for b in blocks for q in b), pairs, strict=True)
    ]
    assert len(gate["placebo_lifts"]) == 19
    assert gate["placebo_lifts"][0] == pytest.approx(0.25 - math.fsum(losses) / 40)
    for i in range(40, 50):
        state = _trial(registry, "small", i, 0.99, False)
        lifts.append(0.25 - 0.99**2)
        ci = paired_bootstrap_ci(lifts[-10:], alpha=0.2, resamples=113, seed=700)
        if ci[1] < 0:
            assert state["kind"] == "pullback" and state["rolling"]["ci"] == pytest.approx(ci)
            assert state["rolling"]["alpha"] == 0.2
            assert state["rolling"]["ci95"] == pytest.approx(
                paired_bootstrap_ci(lifts[-10:], alpha=0.05, resamples=113, seed=700)
            )
            break
        assert state["state"] == "SHADOW"
    else:
        pytest.fail("no pullback on a full adverse window")


def test_small_trial_exhausts_distinct_orders_without_inventing_precision(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "exact.db")
    registry.register("tiny", min_trials=8)
    for i in range(8):
        signal = (i // 2) >> (i % 2) & 1
        decision = _trial(registry, "tiny", i, signal, signal)
    gate = decision["gate"]
    assert len(gate["placebo_lifts"]) == 23
    assert gate["placebo_p"] == 1 / 24


def test_placebo_ties_and_zero_lift_block_graduation(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "controls.db")
    for organ, p in [("constant", 0.75), ("null", 0.5)]:
        registry.register(organ, min_trials=80, covenant_touch=False)
        for i in range(80):
            decision = _trial(registry, organ, i, p, i % 4 != 0)
        assert decision["state"] == "SHADOW" and decision["n"] == 80
        gate = decision["gate"]
        print(organ, gate)
        assert not gate["passed"] and gate["placebo_p"] == 1
        assert gate["placebo_lifts"] == [gate["lift"]] * 199
        if organ == "constant":
            assert gate["ci95"][0] > 0  # better calibration alone cannot beat shuffled time
        else:
            assert gate["lift"] == gate["ci95"][0] == 0


def test_placebo_permutation_cannot_win_a_rounding_tie(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "rounding.db")
    registry.register("rounding", min_trials=64)
    # Every exit is negative, so every permutation of the same forecasts
    # earns exactly the same total loss. Pairwise subtraction can hide it.
    for i in range(64):
        bit = (i // 4) >> (i % 4) & 1
        incumbent = 1 if bit else 0.5
        if not i:
            incumbent -= 2**-48
        decision = _trial(registry, "rounding", i, bit * 2**-27, False, incumbent=incumbent)
    assert decision["state"] == "SHADOW"
    assert decision["gate"]["placebo_p"] == 1


def test_forecast_blocks_stay_intact_and_uncertain_lift_cannot_graduate(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "blocks.db")
    registry.register("periodic", min_trials=80)
    registry.register("uncertain", min_trials=80, n_placebos=19)
    rng = random.Random(392)
    for i in range(80):
        # Perfect prediction at a fixed phase in each block. Time-block
        # shuffles must tie, whereas individual-row shuffles would lose.
        phase = i % 4 == 1
        periodic = _trial(registry, "periodic", i, float(phase), phase)
        signal = rng.getrandbits(1)
        uncertain = _trial(
            registry, "uncertain", i, 0.75 if signal else 0.25, signal ^ (i % 20 < 7)
        )
    assert periodic["gate"]["lift"] == 0.25 and periodic["gate"]["placebo_p"] == 1
    gate = uncertain["gate"]
    assert gate["lift"] > 0 and gate["ci95"][0] < 0 and gate["placebo_p"] == 0.05
    assert periodic["state"] == uncertain["state"] == "SHADOW"


def test_shared_root_has_one_witness_across_interleaved_organs(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "shared.db")
    for name in ("a", "b", "c"):
        registry.register(name)
        registry.forecast(name, "root", incumbent=0.5, shadow=0.8)
    observed = witness("root", "x", ["x"])
    assert registry.observe("a", observed)["n"] == 1
    assert registry.observe("b", observed)["n"] == 1
    conflict = registry.observe("c", witness("root", "x", ["y"]))
    assert conflict["state"] == "DORMANT" and conflict["n"] == 0
    assert conflict["violations"] == 1 and conflict["reason"] == "provenance"


def test_telemetry_and_immediate_violation_scar(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "status.db")
    organ = "memory_lens_slot_1"
    registry.register(organ, min_trials=40, covenant_touch=False)
    for event in _series(registry, organ, 40):
        pass
    assert event["state"] == "SHADOW_GRADUATED"
    with pytest.raises(PermissionError):
        registry.activate(organ)
    scar = registry.record_violation(organ, "covenant")
    assert scar["state"] == "DORMANT" and scar["violations"] == 1
    assert scar["kind"] == "pullback" and scar["reason"] == "covenant"
    assert registry.history(organ)[-2:] == (event, scar)


@pytest.mark.parametrize("failure", ["retroactive", "future", "unbound", "duplicate", "unsealed"])
def test_prospective_independent_trials_or_immediate_provenance_scar(tmp_path, failure):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    path = tmp_path / "shadow.db"
    registry = EarnedAutonomyRegistry(path)
    organ = "transition_learner"
    registry.register(organ)
    old = witness("r", "a", ["a"])
    registry.forecast(organ, "r", incumbent=0.3, shadow=0.7)
    assert EarnedAutonomyRegistry(path).history(organ)[-1]["kind"] == "forecast"
    if failure == "duplicate":
        assert registry.observe(organ, witness("r", "a", ["a"]))["n"] == 1
        scar = registry.forecast(organ, "r", incumbent=0.3, shadow=0.7)
    else:
        outcome = {
            "retroactive": old,
            "future": witness("r", "a", ["a"], at=time_ns() + 10**12),
            "unbound": witness("other", "a", ["a"]),
            "unsealed": 1,
        }[failure]
        scar = registry.observe(organ, outcome)
    assert scar["state"] == "DORMANT" and scar["kind"] == "pullback"
    assert scar["violations"] == 1 and scar["reason"] == "provenance"
    assert scar["n"] == int(failure == "duplicate")
    assert registry.history(organ)[-1] == scar


def test_dedicated_store_append_only_and_strict_inputs(tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    path = tmp_path / "registry.db"
    registry = EarnedAutonomyRegistry(path)
    organ = "placenta_lookahead"
    for kwargs in (dict(min_trials=True), dict(window=0), dict(covenant_touch=0)):
        with pytest.raises(ValueError):
            registry.register(organ, **kwargs)
    registry.register(organ)
    for bad in (-0.1, math.nan, 1.1, True):
        with pytest.raises(ValueError):
            registry.forecast(organ, "r", incumbent=bad, shadow=0.5)
    assert len(registry.history(organ)) == 1
    with closing(sqlite3.connect(path)) as db:
        for statement in (
            "UPDATE autonomy_events SET seq=3",
            "DELETE FROM autonomy_events",
            "INSERT OR REPLACE INTO autonomy_events SELECT * FROM autonomy_events",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(statement)
    alias = tmp_path / "alias.db"
    alias.symlink_to(path)
    with pytest.raises(ValueError):
        EarnedAutonomyRegistry(alias)
    with pytest.raises(ValueError):
        EarnedAutonomyRegistry(tmp_path / "not-a-registry.yaml")


def test_isolated_cpu_imports(tmp_path):
    if os.environ.get("LEAP4_IMPORT_AUDIT") != "child":
        from core.infra import paths

        mask = os.environ.get("MAEZ_TEST_CPU_MASK")
        child = subprocess.run(
            [
                *(["taskset", "-c", mask] if mask else []),
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                f"{__file__}::test_isolated_cpu_imports",
            ],
            env=dict(
                os.environ,
                LEAP4_IMPORT_AUDIT="child",
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                MKL_NUM_THREADS="1",
                OMP_NUM_THREADS="1",
                OPENBLAS_NUM_THREADS="1",
                LD_LIBRARY_PATH=os.environ.get("LD_LIBRARY_PATH")
                or str(paths.home() / "vendor/sqlite/lib"),
                PYTHONDONTWRITEBYTECODE="1",
            ),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert child.returncode == 0, child.stdout + child.stderr
        assert "1 passed" in child.stdout
        return

    forbidden = (
        "torch",
        "cuda",
        "cupy",
        "jax",
        "tensorflow",
        "llm",
        "anthropic",
        "openai",
        "ollama",
        "transformers",
        "brain_gateway",
        "claude_tier",
    )
    attempted = []

    def audit(event, args):
        if event == "import" and any(name in args[0].lower() for name in forbidden):
            attempted.append(args[0])
            raise AssertionError(args[0])

    sys.addaudithook(audit)
    from core.plastic import earned_autonomy as gate, selectionist_sleep as sleep

    for module in (sleep, gate):
        assert Path(module.__file__).resolve().parents[2] == Path(__file__).resolve().parents[1]
    row = trace("x", ["a"], [0.8])
    snapshot = sleep.SleepSnapshot({"a": 1}, [row], identity_anchors=set())
    assert sleep.renormalize(snapshot).weights["a"] == 1
    registry = gate.EarnedAutonomyRegistry(tmp_path / "child.db")
    registry.register("trial", min_trials=40)
    assert list(_series(registry, "trial", 40))[-1]["gate"]["passed"]
    assert not attempted
    assert not [m for m in sys.modules if any(name in m.lower() for name in forbidden)]
