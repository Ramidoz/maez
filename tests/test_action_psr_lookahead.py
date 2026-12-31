"""TEST_ONLY preregistration, prior to implementing the bridge.

24 independently recoded release workflows, one fresh build per horizon (2, 3).
Train on reset trajectories of length <=4. Commit open-loop plans from unseen
length-7 starts. Score first publication within the same budget for all arms.
One primary comparison pooled over both horizons. Resample paired *workflows*
10,000 times (seed 20260910). Rank against 19 independent within-workflow
training action permutations including prefixes (ties lose). No seed selection.
Require >=30pp gain over H1, positive lower 95% limit, beat uniform and all 19.
"""

from dataclasses import FrozenInstanceError
from hashlib import sha256
from importlib import import_module
from itertools import count, product
import json
from pathlib import Path
from random import Random
import sys
from time import perf_counter_ns

import pytest

MODULE = "core.plastic.action_psr_lookahead"
GOAL = ("published", "CHANNEL_SUCCESS")
ENCODER = "release-bins.v1"


@pytest.mark.parametrize("preloaded", [False, True])
def test_isolated_import_audit(preloaded, monkeypatch):
    # Also run as a lone pytest node with third-party plug-in autoload disabled.
    if preloaded:
        # Simulate an unrelated test's module entry, without importing any runtime.
        monkeypatch.setitem(sys.modules, "torch.unrelated", None)
    forbidden = (
        "torch",
        "cuda",
        "cupy",
        "nvidia",
        "transformers",
        "openai",
        "anthropic",
        "ollama",
        "llama_cpp",
        "vllm",
        "daemon",
        "core.actions.action_engine",
        "core.plastic.transition_learner",
        "core.llm",
    )
    before = set(sys.modules)
    api = import_module(MODULE)
    root = Path(__file__).resolve().parents[1] / "core/plastic"
    assert Path(api.__file__).resolve() == root / "action_psr_lookahead.py"
    assert (
        Path(sys.modules["core.plastic.placenta_core"].__file__).resolve()
        == root / "placenta_core.py"
    )
    env = Release(api, 0)
    fit = api.ActionPSRLookahead.fit(env.training())
    restored = api.ActionPSRLookahead.load_state(fit.save_state())
    assert restored.recommend_shadow_plan(GOAL, 3).live_control is False
    assert not [name for name in sys.modules.keys() - before if name.startswith(forbidden)]


@pytest.fixture(scope="module")
def api():
    return import_module(MODULE)


def receipt(**changes):
    row = dict(
        schema_version="execution-receipt-v1",
        execution_root_id="1" * 32,
        action="build",
        provenance_class="test",
        origin="sensor",
        join_class="witnessed",
        standing="lived_witnessed",
        web_tainted=False,
        authority_decision="permitted",
        execution_started=True,
        execution_completed=True,
        result_status="success",
        returncode=0,
    )
    return row | changes


def file_effect(**changes):
    return dict(target_path="/synthetic/target", pre_sha256=None, post_sha256="a" * 64) | changes


def test_canonical_receipt_needs_external_sensor_and_taint_evidence(api, monkeypatch):
    from core.actions.execution_identity import build_execution_receipt

    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    row = build_execution_receipt(
        execution_root_id="e" * 32,
        action="write_file",
        params={},
        tier=2,
        authority_decision="permitted",
        execution_started=True,
        execution_completed=True,
        result_status="success",
        started_at=1,
        ended_at=2,
        state_transition=file_effect(),
        output="No change",
    )
    with pytest.raises(ValueError):
        api.ActionTransitionRecord(row, "a", "b", ENCODER)
    row.update(
        origin="sensor", join_class="witnessed", standing="lived_witnessed", web_tainted=False
    )
    assert api.ActionTransitionRecord(row, "a", "b", ENCODER).outcome_code == "WITNESSED_CHANGE"


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({}, "CHANNEL_SUCCESS"),
        (dict(corroboration={"audit_event": "approved"}), "CHANNEL_SUCCESS"),
        (dict(corroboration=None), "CHANNEL_SUCCESS"),
        (
            dict(result_status="runtime_error", execution_completed=False, returncode=7),
            "CHANNEL_FAILURE",
        ),
        (
            dict(result_status="runtime_error", execution_completed=False, returncode=0),
            "CHANNEL_SUCCESS",
        ),
        (dict(state_transition=file_effect(), returncode=None), "WITNESSED_CHANGE"),
        (dict(state_transition=file_effect(pre_sha256="a" * 64)), "WITNESSED_NO_CHANGE"),
    ],
)
def test_opaque_token_comes_from_channel_or_file_not_handler_prose(api, changes, expected):
    row = receipt(**changes)
    record = api.ActionTransitionRecord(row, "before", "after", ENCODER)
    row.clear()
    assert record.as_tuple() == ("build", "before", "after", expected)
    assert record.standing == "lived_witnessed"
    with pytest.raises(FrozenInstanceError):
        record.action_symbol = "other"


@pytest.mark.parametrize(
    "changes",
    [
        dict(standing="attempt_only"),
        dict(origin="brain_inference"),
        dict(origin="external_web"),
        dict(join_class="attributed"),
        dict(provenance_class="unknown"),
        dict(web_tainted=True),
        dict(web_tainted=0),
        dict(metadata={"web_tainted": True}),
        dict(corroboration=[]),
        dict(corroboration="audit"),
        dict(trust_tier="untrusted"),
        dict(execution_root_id=""),
        dict(action="some unverified prose"),
        dict(authority_decision="refused"),
        dict(execution_started=1),
        dict(execution_completed="true"),
        dict(result_status="pending"),
        dict(result_status="duplicate_suppressed"),
        dict(returncode=None, stdout_excerpt="worked", output_sha256="a" * 64),
        dict(returncode=None, process_timed_out=True),
        dict(returncode=False),
        dict(returncode="0"),
        dict(outcome_code="ATTEMPT_SUCCESS"),
        dict(state_transition=file_effect(operation="read"), returncode=None),
        dict(state_transition=file_effect(operation="READ")),
        dict(state_transition=file_effect(operation={"web_tainted": True})),
        dict(state_transition=file_effect(post_sha256="x" * 64)),
        dict(state_transition=file_effect(pre_sha256="bad")),
        dict(state_transition=file_effect(target_path=" ")),
        dict(state_transition={"target_path": "/tmp/fake", "post_sha256": "c" * 64}),
    ],
)
def test_refuse_unwitnessed_or_conflicting_input(api, changes):
    with pytest.raises(ValueError):
        api.ActionTransitionRecord(receipt(**changes), "before", "after", ENCODER)


def test_absent_provenance_is_unknown_and_bins_are_discrete(api):
    for key in ("origin", "join_class", "standing", "web_tainted", "provenance_class"):
        row = receipt()
        del row[key]
        with pytest.raises(ValueError):
            api.ActionTransitionRecord(row, "a", "b", ENCODER)
    for bad in ("", "I think it worked", None, False):
        with pytest.raises(ValueError):
            api.ActionTransitionRecord(receipt(), "a", bad, ENCODER)


class Release:
    """Independent referee. One release ticket, terminal even on a failed shortcut.

    Staging and signing change hidden state. Both, and a status refresh, can
    give the same visible workspace observation. A direct publish can hit a
    cached signed artifact (1/4). The cache changes outputs only, never T.
    """

    actions = ("op0", "op1", "op2", "op3")

    def __init__(self, api, seed):
        self.api = api
        self.seed = seed
        self.stage, self.sign, self.publish, self.status = Random(f"roles:{seed}").sample(
            self.actions, 4
        )
        self.roots = count(seed << 32)

    def step(self, state, action, cached):
        if state == "spent":
            return "spent", "locked", 1
        if action == self.publish:
            ok = cached or state == "signed"
            return "spent", "published" if ok else "locked", int(not ok)
        if action == self.stage:
            state = "staged"
        if action == self.sign:
            if state == "empty":
                return state, "workspace", 1
            state = "signed"
        return state, "workspace", 0

    def trajectory(self, actions, cached=False):
        state, visible = "empty", "workspace"
        records = []
        for action in actions:
            state, post, rc = self.step(state, action, cached)
            row = receipt(
                action=action,
                execution_root_id=f"{next(self.roots):032x}",
                result_status="runtime_error" if rc else "success",
                execution_completed=not rc,
                returncode=rc,
            )
            records.append(self.api.ActionTransitionRecord(row, visible, post, ENCODER))
            visible = post
        return tuple(records)

    def training(self):
        # Measure each action and its successor fingerprint from each phase.
        for start in ((), (self.stage,), (self.stage, self.sign), (self.publish,)):
            for a, b in product(self.actions, repeat=2):
                path = (*start, a, b)
                for i in range(4 if self.publish in path else 1):
                    yield self.trajectory(path, cached=i == 3)

    def trial(self, horizon):
        rng = Random(f"held-out:{self.seed}:{horizon}")
        start = [self.status] * 7
        start[rng.randrange(5)] = self.sign if horizon == 3 else self.stage
        cached = rng.randrange(4) == 0
        winners = set()
        # Enumerate with the referee, never score the learner's own probabilities.
        for plan in product(self.actions, repeat=horizon):
            state = "empty"
            for action in start:
                state, _, _ = self.step(state, action, cached)
            for i, action in enumerate(plan, 1):
                state, post, rc = self.step(state, action, cached)
                if post == GOAL[0] and rc == 0:
                    winners.add(plan[:i])
                    break
        return self.api.ShadowTrial(self.trajectory(start), GOAL, horizon, frozenset(winners))


@pytest.fixture(scope="module")
def workflow(api):
    env = Release(api, 17)
    return env, api.ActionPSRLookahead.fit(env.training())


def test_learns_delayed_prerequisites_and_distinguishes_aliased_observations(workflow):
    env, model = workflow
    a, b = env.trial(2).history, env.trial(3).history
    assert a[-1].as_tuple() == b[-1].as_tuple()
    assert model.recommend_shadow_plan(GOAL, 2, history=a).actions == (env.sign, env.publish)
    trap = model.recommend_shadow_plan(GOAL, 2, history=b)
    assert trap.actions == (env.publish,)
    assert trap.predicted_probability == pytest.approx(0.25)
    for h in (3, 4):
        plan = model.recommend_shadow_plan(GOAL, h, history=b)
        assert plan.actions == (env.stage, env.sign, env.publish)
        assert plan.predicted_probability == pytest.approx(1)
        assert plan.live_control is False
    for bad in (0, -1, True, 2.5):
        with pytest.raises(ValueError):
            model.recommend_shadow_plan(GOAL, bad)
    with pytest.raises(ValueError):
        model.recommend_shadow_plan(("unmeasured", GOAL[1]), 3)


def test_receipt_needs_encoder_and_corroboration_cannot_create_more_evidence(api):
    with pytest.raises(TypeError):
        api.ActionTransitionRecord(receipt(), "a", "b")
    for bad in (None, "", " ", True):
        with pytest.raises(ValueError):
            api.ActionTransitionRecord(receipt(), "a", "b", encoder_contract_id=bad)
    plain = api.ActionTransitionRecord(receipt(), "a", "b", ENCODER)
    for audit in (None, {}, {"audit_id": "abc", "returncode": 1}):
        row = receipt(corroboration=audit)
        record = api.ActionTransitionRecord(row, "a", "b", ENCODER)
        assert record == plain
        with pytest.raises(ValueError, match="unique roots"):
            api.ActionPSRLookahead.fit([(plain,), (record,)])
        with pytest.raises(ValueError):
            api.ActionTransitionRecord(row | {"returncode": None}, "a", "b", ENCODER)


def test_encoder_is_one_contract_across_fit_history_and_checkpoint(api, workflow):
    env, model = workflow
    other = api.ActionTransitionRecord(
        receipt(action=env.status), "workspace", "workspace", encoder_contract_id="other.v1"
    )
    with pytest.raises(ValueError, match="encoder"):
        api.ActionPSRLookahead.fit([*env.training(), (other,)])
    blob = model.save_state()
    header = json.loads(blob.split(b"\n", 2)[1])
    assert header["encoder_contract_id"] == model.encoder_contract_id == ENCODER
    restored = model.load_state(blob, encoder_contract_id=ENCODER)
    with pytest.raises(ValueError, match="encoder"):
        model.load_state(blob, encoder_contract_id="other.v1")
    for fit in (model, restored):
        with pytest.raises(ValueError, match="encoder"):
            fit.recommend_shadow_plan(GOAL, 2, history=(other,))
    payload = blob.split(b"\n", 1)[1].replace(ENCODER.encode(), b"", 1)
    with pytest.raises(ValueError, match="encoder"):
        model.load_state(sha256(payload).hexdigest().encode() + b"\n" + payload)


def test_horizon_is_bounded_by_work_and_optional_caller_cap(workflow):
    env, model = workflow
    assert model.recommend_shadow_plan(GOAL, 1).actions == (env.publish,)
    assert model.recommend_shadow_plan(GOAL, 5).actions == (env.stage, env.sign, env.publish)
    assert model.recommend_shadow_plan(GOAL, 1, max_candidates=4, max_horizon=1)
    for horizon, limits in (
        (1, dict(max_candidates=3)),
        (2, dict(max_candidates=15)),
        (2, dict(max_horizon=1)),
        (1, dict(max_horizon=True)),
        (1, dict(max_candidates=1.5)),
        (10**12, {}),
    ):
        with pytest.raises(ValueError):
            model.recommend_shadow_plan(GOAL, horizon, **limits)


def test_order_matters_at_the_same_deadline(workflow):
    env, model = workflow
    tail = (env.status,) * 5
    signed = env.trajectory((env.stage, env.sign, *tail))
    staged = env.trajectory((env.sign, env.stage, *tail))
    assert [r.as_tuple() for r in signed[-5:]] == [r.as_tuple() for r in staged[-5:]]
    assert model.recommend_shadow_plan(GOAL, 3, history=signed).actions == (env.publish,)
    assert model.recommend_shadow_plan(GOAL, 3, history=staged).actions == (env.sign, env.publish)


def test_terminal_search_matches_exhaustive_core_predictions_without_episode_access(
    workflow, monkeypatch
):
    env, model = workflow
    history = env.trial(3).history
    prefix = tuple(model.actions.index(r.action_symbol) for r in history)
    monkeypatch.setattr(model._mind, "_episodes", None)
    for goal in (GOAL, ("locked", "CHANNEL_FAILURE"), ("workspace", "CHANNEL_SUCCESS")):
        target = json.dumps(goal, separators=(",", ":"))
        scores = {}
        for depth in range(1, 5):
            for path in product(range(4), repeat=depth):
                names = tuple(model.actions[i] for i in path)
                scores[names] = model._mind.predict_outcome(prefix + path[:-1], path[-1])[target]
        plan = model.recommend_shadow_plan(goal, 4, history=history)
        assert plan.predicted_probability == pytest.approx(scores[plan.actions])
        assert plan.predicted_probability == pytest.approx(max(scores.values()))


def test_reject_mixed_discontinuous_duplicate_or_unmeasured_trajectories(api):
    sample = api.ActionTransitionRecord(receipt(), "a", "b", ENCODER)
    for trajectories in ([], [()], [(sample.as_tuple(),)]):
        with pytest.raises(ValueError, match="witnessed trajectories"):
            api.ActionPSRLookahead.fit(trajectories)
    with pytest.raises(ValueError, match="insufficient successor"):
        api.ActionPSRLookahead.fit([(sample,)])
    other = receipt(execution_root_id="2" * 32)
    for trajectories in (
        [(sample,), (sample,)],
        [(sample, api.ActionTransitionRecord(other, "a", "b", ENCODER))],
        [
            (
                sample,
                api.ActionTransitionRecord(
                    other | {"provenance_class": "ordinary_life"}, "b", "b", ENCODER
                ),
            )
        ],
    ):
        with pytest.raises(ValueError, match="contiguous, single-source"):
            api.ActionPSRLookahead.fit(trajectories)


def test_bit_exact_in_memory_snapshot_and_shadow_invariant(api, workflow, monkeypatch):
    env, model = workflow
    history = env.trial(3).history
    blob = model.save_state()
    checksum, payload = blob.split(b"\n", 1)
    assert checksum.decode() == model.state_digest() == sha256(payload).hexdigest()
    print("TEST_ONLY workflow 17 snapshot SHA-256", checksum.decode())
    assert blob == api.ActionPSRLookahead.fit(Release(api, 17).training()).save_state()
    before = model.recommend_shadow_plan(GOAL, 3, history=history)
    with pytest.raises(FrozenInstanceError):
        model.live_control = True
    monkeypatch.setattr(api.PlacentaMind, "consolidate", lambda self: pytest.fail("refit"))
    after = api.ActionPSRLookahead.load_state(blob)
    assert after.live_control is False
    assert after.recommend_shadow_plan(GOAL, 3, history=history) == before
    assert after.save_state() == model.save_state() == blob
    with pytest.raises(ValueError, match="digest"):
        api.ActionPSRLookahead.load_state(blob[:-1] + bytes([blob[-1] ^ 1]))
    promoted = payload.replace(b'"live_control":false', b'"live_control":true')
    with pytest.raises(ValueError, match="shadow"):
        api.ActionPSRLookahead.load_state(sha256(promoted).hexdigest().encode() + b"\n" + promoted)


def test_preregistered_paired_benchmark(api):
    worlds = []
    shortcut_hits = 0
    for seed in range(24):
        env = Release(api, seed)
        training = tuple(env.training())
        trials = (env.trial(2), env.trial(3))
        assert max(map(len, training)) < min(len(t.history) for t in trials)
        shortcut_hits += sum((env.publish,) in t.successful_prefixes for t in trials)
        worlds.append((training, trials))
    report = api.evaluate_shadow_benchmark(worlds)
    print("TEST_ONLY", report)
    assert report["live_control"] is False
    assert report["n_trials"] == 48 and report["n_worlds"] == 24
    assert report["lookahead_hits"] > report["uniform_hits"]
    assert report["myopic_hits"] == shortcut_hits
    assert report["lift"] == (report["lookahead_hits"] - report["myopic_hits"]) / 48
    assert report["lift"] >= 0.30 and report["ci95"][0] > 0
    assert len(report["placebo_hits"]) == 19
    assert max(report["placebo_hits"]) < report["lookahead_hits"]
    assert report["p_value"] == 0.05


def test_configurable_benchmark_horizons_controls_and_bootstrap(api, monkeypatch):
    env = Release(api, 10)
    worlds = [(tuple(env.training()), (env.trial(1), env.trial(4)))]
    options = dict(horizons=(1, 4), seed=77, resamples=113, n_shuffles=7)
    bootstrap = api.paired_bootstrap_ci
    calls = []

    def capture(diffs, **kwargs):
        calls.append(kwargs)
        return bootstrap(diffs, **kwargs)

    monkeypatch.setattr(api, "paired_bootstrap_ci", capture)
    report = api.evaluate_shadow_benchmark(worlds, **options)
    assert calls == [dict(seed=77, resamples=113)]
    assert report == api.evaluate_shadow_benchmark(worlds, **options)
    assert tuple(report["by_horizon"]) == (1, 4)
    assert len(report["placebo_hits"]) == 7
    assert (
        report["p_value"]
        == (1 + sum(count >= report["lookahead_hits"] for count in report["placebo_hits"])) / 8
    )
    for change in (
        dict(horizons=(1,)),
        dict(horizons=(1, 4, 0)),
        dict(horizons=(1, 1, 4)),
        dict(n_shuffles=0),
        dict(seed=True),
        dict(resamples=0),
    ):
        with pytest.raises(ValueError):
            api.evaluate_shadow_benchmark(worlds, **(options | change))


def test_placebo_ties_count_against_candidate_and_holdout_cannot_leak(api):
    env = Release(api, 8)
    training = tuple(env.training())
    trial = env.trial(3)
    tied = api.ShadowTrial(trial.history, GOAL, 3, frozenset())
    report = api.evaluate_shadow_benchmark([(training, (tied,))])
    assert report["p_value"] == 1 and report["ci95"] == (0, 0)
    with pytest.raises(ValueError, match="held.out"):
        api.evaluate_shadow_benchmark([(training + (trial.history,), (trial,))])
    with pytest.raises(ValueError, match="reused"):
        api.evaluate_shadow_benchmark([(training, (trial,))] * 2)


def test_shadow_latency(workflow):
    env, model = workflow
    histories = (env.trial(2).history, env.trial(3).history)
    for horizon in (2, 3, 4):
        samples = []
        for i in range(300):
            start = perf_counter_ns()
            model.recommend_shadow_plan(GOAL, horizon, history=histories[i % 2])
            samples.append(perf_counter_ns() - start)
        p95_ms = sorted(samples)[284] / 1e6
        print(f"H={horizon} n=300 p95={p95_ms:.6f} ms")
        assert p95_ms < 2.0


def test_full_depth_four_with_no_early_hit(api):
    # Stage -> sign -> seal -> publish. Each operation has a distinct effect
    # on future probes, but all three successful prerequisites look alike.
    actions = ("stage", "sign", "seal", "publish")
    roots = count()

    def trajectory(path):
        phase, visible = 0, "workspace"
        for action in path:
            i = actions.index(action)
            ok = phase < 4 and i <= phase
            if ok:
                phase = i + 1
            if action == "publish":
                phase = 4
            post = "workspace" if phase < 4 else "published" if ok else "locked"
            row = receipt(
                action=action,
                execution_root_id=f"{next(roots):032x}",
                result_status="success" if ok else "runtime_error",
                execution_completed=ok,
                returncode=0 if ok else 1,
            )
            yield api.ActionTransitionRecord(row, visible, post, ENCODER)
            visible = post

    model = api.ActionPSRLookahead.fit(
        trajectory(actions[:phase] + probes)
        for phase in range(5)
        for probes in product(actions, repeat=2)
    )
    samples = []
    for _ in range(300):
        start = perf_counter_ns()
        plan = model.recommend_shadow_plan(GOAL, 4)
        samples.append(perf_counter_ns() - start)
        assert plan.actions == actions
        assert plan.predicted_probability == pytest.approx(1)
    p95_ms = sorted(samples)[284] / 1e6
    print(f"Full H=4 n=300 p95={p95_ms:.6f} ms")
    assert p95_ms < 2.0
