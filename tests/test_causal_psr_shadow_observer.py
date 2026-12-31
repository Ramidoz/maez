"""TEST_ONLY detached receipts, synthetic physiology and a caller-owned scorebook."""

from dataclasses import FrozenInstanceError
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
from random import Random
import subprocess
import sys
from time import time

import pytest

from core.actions.execution_identity import build_execution_receipt
from core.plastic import action_psr_lookahead as psr
from core.plastic.causal_credit_graph import Attribution, JoinRuleContract
from tests.test_action_psr_lookahead import GOAL, Release

MODULE = "core.plastic.causal_psr_shadow_observer"
FLAG = "MAEZ_CAUSAL_PSR_SHADOW"
EPOCH = 1_765_432_100
END = EPOCH + 400_000
ORGAN = "observer.test.v1"
KEY = b"TEST_ONLY innovation key for offline replay"


@pytest.fixture
def observer(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    return import_module(MODULE).CausalPSRShadowObserver


def receipt(i, start=EPOCH + 0.1234567, *, action="workshop_exec", rc=0, end=None, **extra):
    row = build_execution_receipt(
        execution_root_id=f"{i:032x}",
        action=action,
        tier=2,
        params={"cmd": "private_command"},
        started_at=start,
        ended_at=start + 0.25 if end is None else end,
        authority_decision="permitted",
        execution_started=True,
        execution_completed=rc == 0,
        result_status="runtime_error" if rc != 0 else "success",
        returncode=rc,
        failure_reason="private_reason",
        stdout="private_stdout",
        stderr="private_stderr",
        corroboration={"path": "private_path"},
    )
    return row | extra


def annotated(record, start, reset):
    return receipt(
        int(record.execution_root_id, 16),
        start,
        action=record.action_symbol,
        rc=int(record.outcome_code == "CHANNEL_FAILURE"),
        origin="sensor",
        standing="lived_witnessed",
        join_class="witnessed",
        web_tainted=False,
        encoder_contract_id=record.encoder_contract_id,
        pre_state_bin=record.pre_state_bin,
        post_state_bin=record.post_state_bin,
        reset=reset,
    )


def train_psr(watch):
    env = Release(psr, 17)
    clock = EPOCH
    for episode in env.training():
        for step, record in enumerate(episode):
            clock += 1
            event = watch.ingest_receipt(annotated(record, clock, step == 0))
            assert event.transition == record
    return env


def cue(at, label="thermal_spike"):
    return dict(provenance="SENSED", label=label, timestamp_s=at, web_tainted=False, delta=2.5)


def train_both(observer):
    rule = JoinRuleContract(rule_id="thermal.test.v1", lag_bins=((8, 16), (40, 50)), n_shifts=19999)
    watch = observer(contract=rule, verify_cue=lambda row: True)
    env = train_psr(watch)
    rng = Random(93)
    for i in range(80):
        cron = EPOCH + 5000 * i + 1000
        start = cron + rng.randrange(200, 3500) + 0.125
        watch.ingest_receipt(receipt(2 * i, cron, action="timer"))
        watch.ingest_impulse(cue(cron + 12, "cron_spike"))
        watch.ingest_receipt(receipt(2 * i + 1, start, action=env.stage))
        watch.ingest_impulse(cue(start + 12))
        watch.ingest_impulse(cue(start + 56, "fan_spike"))
    watch.fit(start_s=EPOCH, end_s=END)
    return watch, env


def shadow(result):
    assert result.live_control is result.live_influence is False


def test_off_never_consults_inputs_clock_registry_or_files(observer, monkeypatch, tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "off.db")
    registry.register(ORGAN)
    monkeypatch.delenv(FLAG)
    watch = observer(registry=registry, organ=ORGAN)
    db_before = registry.path.read_bytes()
    path = tmp_path / "absent"
    for flag in (None, "0", "false", "yes"):
        if flag:
            monkeypatch.setenv(FLAG, flag)
        assert watch.ingest_receipt(receipt(0)) is None
        assert watch.ingest_impulse(object()) is None
        assert watch.shadow_plan(None) is None
        assert watch.attribute_impulse(None, None) is None
        assert watch.fit(start_s=None, end_s=None) is None
        assert watch.forecast(None, incumbent=None, action=None) is None
        assert watch.observe(None) is None
        assert watch.save_checkpoint(path) is observer.load_checkpoint(path) is None
    assert not path.exists() and registry.path.read_bytes() == db_before
    monkeypatch.setenv(FLAG, "1")
    assert watch.ingest_receipt(receipt(0)) is not None
    watch.save_checkpoint(path)
    monkeypatch.delenv(FLAG)
    assert watch.ingest_receipt(receipt(1)) is None
    monkeypatch.setenv(FLAG, "1")
    watch.save_checkpoint(tmp_path / "after")
    assert (tmp_path / "after").read_bytes() == path.read_bytes()


def test_never_live(observer):
    for flag in ("live_control", "live_influence"):
        with pytest.raises(PermissionError):
            observer(**{flag: True})
        with pytest.raises(AttributeError):
            setattr(observer(), flag, True)
    for method in ("activate", "activate_live", "enable_live_control", "enable_live_influence"):
        with pytest.raises(PermissionError):
            getattr(observer(), method)()


def test_real_writer_exact_clock_exit_timeout_attempts_and_root_identity(observer):
    watch = observer()
    row = receipt(0, rc=124)
    result = watch.ingest_receipt(row)
    shadow(result)
    assert result.started_at_ns == EPOCH * 10**9 + 123456700
    assert result.ended_at_ns == EPOCH * 10**9 + 373456700
    assert result.outcome_class == 124 and result.transition is None
    assert watch.ingest_receipt(row | {"stdout_excerpt": "different"}) is None
    with pytest.raises(ValueError, match="conflicting"):
        watch.ingest_receipt(row | {"execution_fingerprint": "e" * 32})
    with pytest.raises(ValueError):
        watch.ingest_receipt(row | {"returncode": 0})
    assert (
        watch.ingest_receipt(
            receipt(1, rc=0, execution_completed=False, result_status="runtime_error")
        ).outcome_class
        == 0
    )
    missing = receipt(2, rc=None, failure_reason="timeout")
    assert watch.ingest_receipt(missing).outcome_class == "unknown"
    timeout = watch.ingest_receipt(receipt(3, rc=None, process_timed_out=True))
    assert timeout.outcome_class == "timeout" and timeout.transition is None
    denied = receipt(
        4,
        rc=None,
        authority_decision="refused",
        execution_started=False,
        result_status="authority_refused",
    )
    assert watch.ingest_receipt(denied).outcome_class == "refused"
    assert (
        watch.ingest_receipt(
            receipt(5, rc=None, execution_started=False, result_status="input_error")
        ).outcome_class
        == "unexecuted"
    )
    watch.fit(start_s=EPOCH, end_s=END)
    assert watch.psr is None
    assert watch.ingest_receipt(denied) is None


@pytest.mark.parametrize(
    "bad",
    [
        dict(returncode=True),
        dict(process_timed_out=True),
        dict(execution_started=False),
        dict(started_at=float("nan")),
        dict(ended_at=0),
        dict(execution_root_id="bad"),
        dict(execution_fingerprint="private_fingerprint"),
        dict(action="private prose"),
        dict(web_tainted=True),
        dict(origin="brain_inference"),
        dict(provenance_class="unknown"),
        dict(join_class="attributed"),
        dict(standing="attempt_only"),
        dict(result_status="pending"),
        dict(pre_state_bin="a"),
        dict(metadata={"web_tainted": True}),
    ],
)
def test_bad_receipt_does_not_consume_root(observer, bad):
    watch = observer()
    with pytest.raises(ValueError):
        watch.ingest_receipt(receipt(0) | bad)
    assert watch.ingest_receipt(receipt(0)).outcome_class == 0
    with pytest.raises(ValueError):
        watch.ingest_receipt(receipt(1, provenance_class="ordinary_life"))


def test_transition_requires_witness_reset_order_and_continuity(observer):
    env = Release(psr, 14)
    a, b = next(env.training())
    first, second = annotated(a, EPOCH, True), annotated(b, EPOCH + 1, False)
    watch = observer()
    for key in ("origin", "standing", "web_tainted", "join_class", "reset"):
        with pytest.raises(ValueError):
            watch.ingest_receipt({k: v for k, v in first.items() if k != key})
    with pytest.raises(ValueError):
        watch.ingest_receipt(second)
    watch.ingest_receipt(first)
    with pytest.raises(ValueError, match="conflicting"):
        watch.ingest_receipt(first | {"reset": False})
    for change in (
        dict(started_at=EPOCH),
        dict(pre_state_bin="different"),
        dict(encoder_contract_id="other"),
    ):
        with pytest.raises(ValueError):
            watch.ingest_receipt(second | change)
    watch.ingest_receipt(receipt(888, EPOCH + 0.5, rc=None))
    with pytest.raises(ValueError):
        watch.ingest_receipt(second)


def test_projection_preserves_file_witness_and_refuses_truncated_process_row(observer, tmp_path):
    watch = observer()
    for missing in ("returncode", "execution_fingerprint", "state_transition"):
        truncated = receipt(0)
        del truncated[missing]
        with pytest.raises(ValueError):
            watch.ingest_receipt(truncated)
    row = annotated(next(Release(psr, 14).training())[0], EPOCH, True)
    file = dict(target_path="/private_location", pre_sha256=None, post_sha256="a" * 64)
    row.update(returncode=None, state_transition=file)
    event = watch.ingest_receipt(row)
    assert event.transition.outcome_code == "WITNESSED_CHANGE"
    path = tmp_path / "prefit"
    watch.save_checkpoint(path)
    assert b"private_" not in path.read_bytes()
    restored = observer.load_checkpoint(path)
    assert restored.ingest_receipt(row) is None
    with pytest.raises(ValueError, match="conflicting"):
        restored.ingest_receipt(row | {"state_transition": dict(file, post_sha256="b" * 64)})


def test_cues_require_receiver_authentication_utc_and_closed_schema(observer):
    with pytest.raises(ValueError):
        observer().ingest_impulse(cue(0) | {"authenticated": True})
    watch = observer(verify_cue=lambda row: row["timestamp_s"] > 0)
    with pytest.raises(ValueError):
        watch.ingest_impulse(cue(0))
    for bad in (
        dict(web_tainted=True),
        dict(web_tainted=0),
        dict(provenance="INFERRED"),
        dict(label="web prose"),
        dict(text="secret"),
        dict(origin="external_web"),
        dict(delta=float("inf")),
        dict(timestamp_s=True),
        dict(ts_boottime=2),
    ):
        with pytest.raises(ValueError):
            watch.ingest_impulse(cue(1) | bad)
    impulse = watch.ingest_impulse(cue(2.125))
    shadow(impulse)
    assert impulse.timestamp_ns == 2125000000
    assert watch.ingest_impulse(cue(2.125)) is None


def test_receiver_never_projects_unverified_replacement_input(observer):
    original = cue(1)

    def verify(snapshot):
        original["label"] = "unverified"
        return snapshot == cue(1)

    pulse = observer(verify_cue=verify).ingest_impulse(original)
    assert pulse.label == "thermal_spike"


def test_signed_jetson_uses_receiver_boot_anchor_and_replay_watermark(observer, tmp_path):
    from devices.jetson_physiology.jetson_physiology import innovation_filter as edge

    detector = edge.EdgeInnovationFilter()
    for tick in range(128):
        detector.step({"heat": 40}, tick)
    native = detector.step({"heat": 80}, 128.123456789)
    signature = edge.sign_innovation(native, KEY)
    options = dict(innovation_key=KEY, boot_id=native["boot_id"], boot_utc_s=EPOCH)
    watch = observer(**options)
    watch.fit(start_s=EPOCH, end_s=EPOCH + 120)
    for bad, sig in (
        (native, None),
        (native | {"seq": 2}, signature),
        (native | {"web_tainted": True}, signature),
    ):
        with pytest.raises(ValueError):
            watch.ingest_impulse(bad, signature=sig)
    with pytest.raises(ValueError):
        observer(**(options | {"boot_id": "other"})).ingest_impulse(native, signature=signature)
    pulse = watch.ingest_impulse(native, signature=signature)
    assert pulse.timestamp_ns == (EPOCH + 128) * 10**9 + 123456789
    path = tmp_path / "jetson"
    watch.save_checkpoint(path)
    assert KEY not in path.read_bytes()
    restored = observer.load_checkpoint(path, innovation_key=KEY)
    result = restored.attribute_impulse(pulse.label, timestamp_ns=pulse.timestamp_ns)
    assert result.timestamp_ns == pulse.timestamp_ns and not result.candidates
    with pytest.raises(ValueError):
        restored.attribute_impulse(pulse.label, EPOCH, timestamp_ns=pulse.timestamp_ns)
    with pytest.raises(ValueError):
        restored.ingest_impulse(native, signature=signature)


def test_frozen_holm_graph_beats_placebos_and_cron_needs_real_intermediate(observer):
    watch, env = train_both(observer)
    graph = watch.graph
    assert {e.effect_type for e in graph.edges} == {"thermal_spike", "fan_spike"}
    assert all(e.p_value <= graph.contract.alpha / graph.family_size for e in graph.edges)
    assert all(e.support == 80 and len(e.placebo_hits) == 19999 for e in graph.edges)
    start = END + 10.125
    action = receipt(1000, start, action=env.stage)
    watch.ingest_receipt(action)
    watch.ingest_receipt(receipt(1001, start, action="timer"))
    watch.ingest_impulse(cue(start + 12, "cron_spike"))
    assert not watch.attribute_impulse("cron_spike", start + 12).candidates
    watch.ingest_impulse(cue(start + 56, "fan_spike"))
    assert not watch.attribute_impulse("fan_spike", start + 56).candidates
    watch.ingest_impulse(cue(start + 12))
    direct = watch.attribute_impulse("thermal_spike", start + 12)
    second = watch.attribute_impulse("fan_spike", start + 56)
    for attribution, lags in ((direct, (12,)), (second, (12, 44))):
        shadow(attribution)
        assert isinstance(attribution, Attribution)
        assert attribution.standing == "shadow_hypothesis"
        assert attribution.provenance == "attributed"
        assert attribution.join_rule_version == "thermal.test.v1"
        assert attribution.graph_digest == graph.graph_digest
        assert (attribution.lower_bound, attribution.upper_bound) == (0.4, 0.6)
        (candidate,) = attribution.candidates
        assert candidate.execution_root_id == action["execution_root_id"]
        assert candidate.lags_s == lags
    report = watch.shadow_plan(env.actions, horizon=3, goal=GOAL)
    assert set(report.warnings) == {direct, second}
    assert report.join_rule_version == direct.join_rule_version
    with pytest.raises(ValueError):
        watch.attribute_impulse("thermal_spike", EPOCH + 5)
    with pytest.raises(ValueError):
        watch.ingest_receipt(receipt(1002, END - 10))


@pytest.mark.parametrize("horizon", [2, 3])
def test_measured_lookahead_beats_greedy_with_same_action_budget(observer, horizon):
    watch = observer()
    env = train_psr(watch)
    watch.fit(start_s=EPOCH, end_s=END)
    trial = env.trial(horizon)
    for i, record in enumerate(trial.history):
        watch.ingest_receipt(annotated(record, END + i, i == 0))
    before = watch.psr.save_state()
    greedy = watch.shadow_plan(env.actions, horizon=1, goal=GOAL)
    report = watch.shadow_plan(reversed(env.actions), horizon=horizon, goal=GOAL)
    shadow(report)
    best = report.ranking[0]
    shadow(best)
    assert {plan.actions[0] for plan in report.ranking} == set(env.actions)
    assert best.actions == (env.stage, env.sign, env.publish)[-horizon:]
    assert best.predicted_probability == pytest.approx(1)
    assert greedy.ranking[0].actions == (env.publish,)
    assert greedy.ranking[0].predicted_probability == pytest.approx(0.25)

    # Score the full 1-in-4 cache distribution with the independent referee.
    # Publishing spends the ticket even on a miss, so H=1 cannot repair a miss.
    def hits(plan):
        count = 0
        for cached in (False, False, False, True):
            state = "empty"
            for record in trial.history:
                state, _, _ = env.step(state, record.action_symbol, cached)
            for action in plan:
                state, post, rc = env.step(state, action, cached)
                if post == GOAL[0] and rc == 0:
                    count += 1
                    break
        return count

    assert hits(best.actions) == 4
    assert hits(greedy.ranking[0].actions * horizon) == 1
    restricted = watch.shadow_plan([env.stage, env.sign], horizon=horizon, goal=GOAL)
    assert all(env.publish not in plan.actions for plan in restricted.ranking)
    assert watch.psr.save_state() == before
    with pytest.raises(FrozenInstanceError):
        report.live_control = True
    for group, depth in ((["other"], 2), ([], 3), (env.actions, 1000000)):
        with pytest.raises(ValueError):
            watch.shadow_plan(group, horizon=depth, goal=GOAL)


def test_broken_held_out_chain_needs_new_chronological_reset(observer):
    watch = observer()
    env = train_psr(watch)
    watch.fit(start_s=EPOCH, end_s=END)
    step = env.trajectory([env.stage])[0]
    watch.ingest_receipt(annotated(step, END + 20, True))
    watch.ingest_receipt(receipt(1000, END + 21, rc=None))
    with pytest.raises(ValueError, match="reset"):
        watch.shadow_plan(env.actions, goal=GOAL)
    new = env.trajectory([env.stage])[0]
    with pytest.raises(ValueError):
        watch.ingest_receipt(annotated(new, END, True))
    watch.ingest_receipt(annotated(new, END + 22, True))
    assert watch.shadow_plan(env.actions, goal=GOAL).ranking[0].actions == (env.sign, env.publish)


def scorebook(observer, tmp_path):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry

    registry = EarnedAutonomyRegistry(tmp_path / "isolated.sqlite")
    registry.register(ORGAN)
    watch = observer(registry=registry, organ=ORGAN)
    env = train_psr(watch)
    watch.fit(start_s=EPOCH, end_s=END)
    return watch, env, registry


def test_commit_before_process_then_settle_only_with_original_sealed_return(observer, tmp_path):
    from core.actions.os_witness import ProcessChannelWitness
    from core.memory.reconsolidation_graph import ProcessOutcome

    watch, env, registry = scorebook(observer, tmp_path)
    root = f"{1000:032x}"
    forecast = watch.forecast(root, action=env.publish, incumbent=0.5)
    shadow(forecast)
    assert forecast.shadow == pytest.approx(0.25)
    pending = tmp_path / "pending"
    watch.save_checkpoint(pending)
    with pytest.raises(ValueError):
        observer.load_checkpoint(pending)
    watch = observer.load_checkpoint(pending, registry=registry)
    start = time()
    cp = subprocess.run([sys.executable, "-I", "-c", "raise SystemExit(7)"], check=False)
    end = time()
    outcome = ProcessOutcome(root, end, ProcessChannelWitness.from_completed_process(cp))
    event = watch.ingest_receipt(receipt(1000, start, end=end, action=env.publish, rc=7))
    assert forecast.recorded_at_ns < event.started_at_ns < event.ended_at_ns == outcome.observed_at
    assert registry.history(ORGAN)[-1]["kind"] == "forecast"
    score = watch.observe(outcome)
    shadow(score)
    assert score.truth == 0
    witness = registry.history(ORGAN)[-1]
    assert witness["kind"] == "witness" and witness["root_id"] == root
    assert witness["lift"] == pytest.approx(0.1875)
    with pytest.raises(ValueError):
        observer.load_checkpoint(pending, registry=registry)
    with pytest.raises(ValueError):
        watch.forecast(root, action=env.publish, incumbent=0.5)
    with pytest.raises(ValueError):
        watch.observe(outcome)


@pytest.mark.parametrize(
    "fault",
    [
        "root",
        "action",
        "late",
        "one_ns",
        "wrong_code",
        "timeout",
        "unsealed",
        "no_receipt",
        "coincident",
    ],
)
def test_no_binary_score_on_provenance_or_clock_failure(observer, tmp_path, fault):
    from core.actions.os_witness import ProcessChannelWitness
    from core.memory.reconsolidation_graph import ProcessOutcome, utc_nanoseconds

    watch, env, registry = scorebook(observer, tmp_path)
    root = f"{1000:032x}"
    watch.forecast(root, action=env.publish, incumbent=0.5)
    start = time() if fault != "late" else END
    cp = subprocess.run([sys.executable, "-I", "-c", "pass"], check=True)
    end = time()
    if fault == "coincident":
        start = end
    channel = ProcessChannelWitness.from_completed_process(cp)
    if fault == "timeout":
        channel = ProcessChannelWitness.from_timeout(subprocess.TimeoutExpired([], 1))
    if fault != "no_receipt":
        watch.ingest_receipt(
            receipt(
                1000,
                start,
                end=end,
                action=env.stage if fault == "action" else env.publish,
                rc=None if fault == "timeout" else int(fault == "wrong_code"),
                process_timed_out=fault == "timeout",
            )
        )
    outcome = ProcessOutcome(
        "b" * 32 if fault == "root" else root,
        utc_nanoseconds(end) - int(fault == "one_ns"),
        channel,
    )
    with pytest.raises(ValueError):
        watch.observe(cp if fault == "unsealed" else outcome)
    history = registry.history(ORGAN)
    assert all(e["kind"] != "witness" for e in history)
    assert history[-1]["state"] == "DORMANT"


def test_sealed_checkpoint_both_models_watermark_and_history(observer, tmp_path):
    watch, env = train_both(observer)
    root = annotated(env.trajectory([env.stage])[0], END, True)
    watch.ingest_receipt(root)
    watch.ingest_impulse(cue(END + 12))
    path = tmp_path / "first"
    watch.save_checkpoint(path)
    data = path.read_bytes()
    assert path.stat().st_mode & 0o077 == 0
    for secret in (b"private_", b"stdout_excerpt", b"failure_reason", b"corroboration"):
        assert secret not in data
    restored = observer.load_checkpoint(path, verify_cue=lambda row: True)
    shadow(restored)
    assert restored.graph.save_state() == watch.graph.save_state()
    assert restored.psr.save_state() == watch.psr.save_state()
    assert restored.ingest_receipt(root) is None
    assert restored.ingest_receipt(receipt(0, EPOCH + 1000, action="timer")) is None
    assert restored.shadow_plan(env.actions, goal=GOAL) == watch.shadow_plan(env.actions, goal=GOAL)
    assert restored.shadow_plan(env.actions, goal=GOAL).ranking[0].actions == (
        env.sign,
        env.publish,
    )
    restored.save_checkpoint(tmp_path / "second")
    assert data == (tmp_path / "second").read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    with pytest.raises(ValueError):
        observer.load_checkpoint(path)
    seal, payload = data.split(b"\n", 1)
    assert sha256(payload).hexdigest().encode() == seal
    forged = json.loads(payload)
    forged["live_influence"] = True
    bad = json.dumps(forged, sort_keys=True, separators=(",", ":")).encode()
    path.write_bytes(sha256(bad).hexdigest().encode() + b"\n" + bad)
    with pytest.raises((ValueError, PermissionError)):
        observer.load_checkpoint(path)


def test_checkpoint_live_paths_and_aliases_are_refused(observer, tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    watch = observer()
    original = tmp_path / "safe"
    watch.save_checkpoint(original)
    sym, hard = tmp_path / "sym", tmp_path / "hard"
    sym.symlink_to(original)
    hard.hardlink_to(original)
    for dest in (sym, hard, tmp_path / "memory" / "x", tmp_path / "logs" / "x"):
        with pytest.raises(ValueError):
            watch.save_checkpoint(dest)
        with pytest.raises(ValueError):
            observer.load_checkpoint(dest)


@pytest.mark.parametrize("alias", ["double_slash", "linked_data", "configured_receipts"])
def test_checkpoint_refuses_canonical_live_root_alias(observer, tmp_path, monkeypatch, alias):
    live = tmp_path / "live"
    (live / "logs").mkdir(parents=True)
    dest = live / "logs" / "snapshot"
    watch = observer()
    if alias == "configured_receipts":
        dest = tmp_path / "separate_sink"
        monkeypatch.setenv("MAEZ_EXECUTION_RECEIPTS_LOG", str(dest))
    elif alias == "linked_data":
        link = tmp_path / "link"
        link.symlink_to(live, target_is_directory=True)
        monkeypatch.setenv("MAEZ_DATA", str(link))
    else:
        monkeypatch.setenv("MAEZ_DATA", str(live))
        dest = "/" + str(dest)
    with pytest.raises(ValueError):
        watch.save_checkpoint(dest)
    assert not Path(dest).exists()
    with pytest.raises(ValueError):
        observer.load_checkpoint(dest)


def test_cpu_only_in_clean_interpreter(tmp_path):
    import sysconfig

    script = """
import sys
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
forbidden = ("torch", "cuda", "cupy", "nvidia", "llm", "openai", "anthropic",
             "ollama", "transformers", "llama_cpp", "brain_gateway", "daemon",
             "core.actions.action_engine", "core.plastic.transition_learner")
attempted = []
def audit(event, args):
    if event == "import" and any(word in args[0].lower() for word in forbidden):
        attempted.append(args[0])
        raise AssertionError(args[0])
sys.addaudithook(audit)
from core.plastic import causal_psr_shadow_observer as mod
assert Path(mod.__file__).resolve().parents[2] == Path(sys.argv[1])
from tests.test_causal_psr_shadow_observer import train_psr, GOAL, EPOCH, END
from core.plastic.earned_autonomy import EarnedAutonomyRegistry
registry = EarnedAutonomyRegistry("isolated.db")
obs = mod.CausalPSRShadowObserver(registry=registry)
import os
opened = []
def no_io(event, args):
    if event == "open" and os.environ.get("MAEZ_CAUSAL_PSR_SHADOW") == "0":
        opened.append(event)
sys.addaudithook(no_io)
os.environ["MAEZ_CAUSAL_PSR_SHADOW"] = "0"
assert obs.ingest_receipt({}) is obs.ingest_impulse({}) is None
assert obs.forecast(None, action=None, incumbent=None) is obs.observe(None) is None
assert obs.shadow_plan(None) is obs.attribute_impulse(None, None) is None
assert obs.save_checkpoint("model") is obs.load_checkpoint("model") is None
assert not opened
os.environ["MAEZ_CAUSAL_PSR_SHADOW"] = "1"
env = train_psr(obs)
obs.fit(start_s=EPOCH, end_s=END)
obs.save_checkpoint("model")
replay = mod.CausalPSRShadowObserver.load_checkpoint("model")
assert not replay.shadow_plan(env.actions, goal=GOAL).live_control
assert not attempted
assert not [m for m in sys.modules if any(word in m.lower() for word in forbidden)]
"""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(Path(__file__).resolve().parents[1]),
            sysconfig.get_path("purelib"),
        ],
        env=dict(
            os.environ,
            MAEZ_CAUSAL_PSR_SHADOW="1",
            MAEZ_PROVENANCE_CLASS="test",
            MAEZ_HOME=str(tmp_path),
            MAEZ_DATA=str(tmp_path),
        ),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
