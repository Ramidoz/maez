"""Offline Decision 24 fixtures. Only the checkout supplies this unstaged detector."""

import ast
import hashlib
import hmac
import json
import math
import os
import random
import stat
import time
from collections import Counter
from pathlib import Path

import pytest

from devices.jetson_physiology.jetson_physiology import innovation_filter as limb
from devices.jetson_physiology.jetson_physiology import wire


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


# Native means and marginal standard deviations, in wire order. No real telemetry.
MEANS = (5600, 1850, 1090, 46, 44, 42, 43, 41, 47, 96, 22, 40, 0.7)
SD = (100, 60, 35, 0.4, 0.3, 0.2, 0.1, 0.25, 0.5, 2, 4, 0.1, 0.05)


def stream(seed, ticks, rho=0.6):
    rng = random.Random(seed)
    noise = [rng.gauss(0, 1) for _ in MEANS]
    for _ in range(ticks):
        noise = [rho * x + math.sqrt(1 - rho * rho) * rng.gauss(0, 1) for x in noise]
        yield {
            k: mean + scale * x
            for k, mean, scale, x in zip(wire.CHANNELS, MEANS, SD, noise, strict=True)
        }


def warm(values, ticks=256):
    model = limb.EdgeInnovationFilter()
    for i in range(ticks):
        assert model.step(values, ts_boottime=i) is None
    return model


def test_stdlib_physical_limb_and_py310():
    path = Path(wire.__file__).with_name("innovation_filter.py")
    assert path.is_file(), "missing offline innovation filter"
    tree = ast.parse(path.read_text(), feature_version=(3, 10))
    allowed = {
        "dataclasses",
        "hashlib",
        "hmac",
        "json",
        "math",
        "os",
        "pathlib",
        "re",
        "sys",
        "tempfile",
        "typing",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name in allowed for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert not node.level and node.module in allowed
            assert not {"Self", "StrEnum", "Unpack", "Required", "NotRequired"} & {
                a.name for a in node.names
            }
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"UTC", "Self", "TaskGroup", "fma", "sumprod", "cbrt"}


def test_config_controls_warmup_channel_retention_and_emission_budget(tmp_path):
    options = dict(horizon=16, warmup_pairs=2, burst=1.5, max_channels=2, boot_id="boot.3")
    model = limb.EdgeInnovationFilter(**options)
    slower = limb.EdgeInnovationFilter(horizon=16)
    assert slower.to_state_dict()["warmup_pairs"] == 4
    for tick in range(3):
        for detector in (model, slower):
            assert detector.step({"z": 0, "a": 0, "b": 0}, tick) is None
    assert set(model.channels) == {"a", "b"}
    assert slower.step({"a": 5}, 3) is None
    assert model.step({"a": 5}, 3)["event_kind"] == "impulse"
    assert model.tokens == 0.5
    path = tmp_path / "configured.json"
    model.save(path)
    restored = limb.EdgeInnovationFilter.load(path)
    state = restored.to_state_dict()
    assert {k: state[k] for k in options} == options
    assert state == model.to_state_dict()
    assert restored.step({"a": 5}, 4) is None
    assert restored.suppressed == 1
    for tick in range(5, 50):
        assert restored.step({"a": 5}, tick) is None
    assert restored.channels["a"].support == 16
    assert restored.tokens == 1.5


@pytest.mark.parametrize("bad", [
    {"horizon": 0}, {"horizon": True}, {"horizon": 4.5},
    {"warmup_pairs": 0}, {"warmup_pairs": True}, {"warmup_pairs": 257},
    {"burst": 0.5}, {"burst": math.inf}, {"burst": math.nan}, {"burst": True},
    {"max_channels": 0}, {"max_channels": False}, {"max_channels": 1.5},
    {"max_channels": 65},
    {"boot_id": ""}, {"boot_id": "two words"}, {"boot_id": "x" * 65},
])
def test_invalid_configuration_rejected_on_construction_and_restore(bad):
    with pytest.raises(ValueError):
        limb.EdgeInnovationFilter(**bad)
    state = limb.EdgeInnovationFilter().to_state_dict()
    with pytest.raises(ValueError):
        limb.EdgeInnovationFilter.from_state_dict(state | bad)


def test_checkpoint_checks_moments_and_budget_against_its_own_limits():
    state = warm({"a": 1, "b": 2}).to_state_dict()
    assert state["horizon"] == 256 and state["warmup_pairs"] == 64
    assert state["max_channels"] == 64 and state["burst"] == 4.0
    for patch in ({"warmup_pairs": None}, {"max_channels": 1}, {"burst": 2},
                  {"horizon": 16, "warmup_pairs": 4}):
        with pytest.raises(ValueError):
            limb.EdgeInnovationFilter.from_state_dict(state | patch)


def test_signature_binds_boot_and_checks_receiver_sequence(monkeypatch):
    key = bytes(range(32))
    model = limb.EdgeInnovationFilter(boot_id="boot-A")
    for tick in range(65):
        assert model.step({"cpu_c": 45}, tick) is None
    event = model.step({"cpu_c": 60}, 65)
    assert event["boot_id"] == "boot-A"
    signature = limb.sign_innovation(event, key)
    comparisons = []
    compare = hmac.compare_digest

    def checked(left, right):
        comparisons.append((left, right))
        return compare(left, right)

    monkeypatch.setattr(hmac, "compare_digest", checked)
    verify = limb.verify_innovation
    assert verify(event, signature, key, expected_boot_id="boot-A", last_seq=0)
    assert (signature, signature) in comparisons
    assert not verify(event, signature, key, expected_boot_id="boot-B", last_seq=0)
    assert not verify(event | {"boot_id": "boot-B"}, signature, key, expected_boot_id="boot-B")
    assert not verify(event | {"seq": 2}, signature, key, last_seq=1)
    for seq in (1, 2, -1, False, 0.5):
        assert not verify(event, signature, key, last_seq=seq)
    for bad in (None, "é" * 64, "f" * 64, signature[:-1]):
        assert not verify(event, bad, key)
    assert not verify(event, signature, key[::-1])
    assert not verify(event, signature, b"short")
    assert not verify({}, signature, key)
    with pytest.raises(ValueError):
        limb.sign_innovation(event | {"boot_id": "bad id"}, key)


def test_new_boot_after_restore_breaks_adjacency_even_at_same_boottime():
    model = warm({"load1": 2})
    first = model.step({"load1": 7}, 256)
    restored = limb.EdgeInnovationFilter.from_state_dict(model.to_state_dict())
    assert restored.step({"load1": 7}, 256, boot_id="next") is None
    assert restored.channels["load1"].pending is None
    assert restored.tokens == model.tokens
    event = restored.step({"load1": 7}, 257)
    assert event["event_kind"] == "impulse"
    assert event["boot_id"] == "next" != first["boot_id"]
    assert event["seq"] > first["seq"]


@pytest.mark.parametrize("rho", [0.0, 0.75, 0.95])
def test_stationary_negative_control(rho):
    model = limb.EdgeInnovationFilter()
    counts = Counter()
    for tick, values in enumerate(stream(1729, 2000, rho)):
        event = model.step(values, ts_boottime=tick)
        if event:
            counts[event["event_kind"]] += 1
    dropped = model.to_state_dict()["suppressed"]
    print(f"stationary rho={rho} events={dict(counts)} suppressed={dropped} ticks=2000")
    # A depleted bucket must not be the explanation for a quiet negative control.
    assert (sum(counts.values()) + dropped) / 2000 < 0.01


def test_injected_spikes_steps_and_returns():
    trials = 40
    hits = Counter()
    late = 0
    for trial in range(trials):
        model = limb.EdgeInnovationFilter()
        temperature = 3 + trial % 6
        rail = trial % 3
        sign = -1 if trial % 2 else 1
        jump = sign * (7 + trial % 5) * SD[rail]
        found = set()
        for tick, values in enumerate(stream(300 + trial, 640, (trial % 4) / 5)):
            if tick == 240:
                # A different channel's onset must not earn credit for the injection.
                control = limb.EdgeInnovationFilter.from_state_dict(model.to_state_dict())
                assert control.step(values, ts_boottime=tick) is None
                values[wire.CHANNELS[temperature]] += (8 + trial % 4) * SD[temperature]
            if 320 <= tick < 480:
                values[wire.CHANNELS[rail]] += jump
            dropped = model.suppressed
            event = model.step(values, ts_boottime=tick)
            if 336 <= tick < 480 or tick >= 496:
                late += (event is not None) + model.suppressed - dropped
            if not event:
                continue
            kind = event["event_kind"]
            if tick == 240 and kind == "impulse":
                if event["channel_residuals"][wire.CHANNELS[temperature]] > 0:
                    found.add(kind)
            delta = event["baseline_shift_summary"].get(wire.CHANNELS[rail], 0)
            if 320 <= tick < 328 and kind == "regime_shift" and delta * jump > 0:
                found.add(kind)
            if 480 <= tick < 488 and kind == "recovery" and delta * jump < 0:
                found.add(kind)
        hits.update(found)
    tail_ticks = trials * 2 * 144
    print(f"recall hits={dict(hits)} trials={trials} settled={late}/{tail_ticks}")
    for kind in ("impulse", "regime_shift", "recovery"):
        assert hits[kind] / trials >= 0.95
    assert late / tail_ticks < 0.01


def test_background_variation_does_not_starve_confirmed_return():
    # This fixture previously exhausted the shared budget with transient CPU drift.
    model = limb.EdgeInnovationFilter()
    returns = []
    for t, row in enumerate(stream(337, 488, 0.2)):
        if 320 <= t < 480:
            row["VDD_CPU_GPU_CV_mw"] -= 540
        event = model.step(row, ts_boottime=t)
        if event and t >= 480 and event["event_kind"] == "recovery":
            returns.append(event["baseline_shift_summary"]["VDD_CPU_GPU_CV_mw"])
    assert len(returns) == 1 and returns[0] > 0


def test_power_impulse_and_sustained_thermal_step():
    trials = 40
    hits = Counter()
    late = 0
    for trial in range(trials):
        model = limb.EdgeInnovationFilter()
        found = set()
        for t, row in enumerate(stream(8000 + trial, 560, (trial % 5) / 5)):
            if t == 256:
                control = limb.EdgeInnovationFilter.from_state_dict(model.to_state_dict())
                assert control.step(row, ts_boottime=t) is None
                row["VDD_IN_mw"] += 800
            if 360 <= t < 520:
                row["cpu_c"] += 2  # five marginal standard deviations
            dropped = model.suppressed
            event = model.step(row, ts_boottime=t)
            if 376 <= t < 520 or t >= 536:
                late += (event is not None) + model.suppressed - dropped
            if not event:
                continue
            kind = event["event_kind"]
            delta = event["baseline_shift_summary"].get("cpu_c", 0)
            if t == 256 and kind == "impulse" and event["channel_residuals"]["VDD_IN_mw"] > 0:
                found.add(kind)
            if 360 <= t < 376 and kind == "regime_shift" and delta > 0:
                found.add(kind)
            if 376 <= t < 520:
                assert not (kind == "recovery" and delta), "false thermal recovery"
            if 520 <= t < 536 and kind == "recovery" and delta < 0:
                found.add(kind)
        hits.update(found)
    tail_ticks = trials * (144 + 24)
    print(
        f"power spike / thermal step hits={dict(hits)} trials={trials} settled={late}/{tail_ticks}"
    )
    assert late / tail_ticks < 0.01
    for kind in ("impulse", "regime_shift", "recovery"):
        assert hits[kind] / trials >= 0.95


def test_one_impulse_cannot_define_the_entire_tail():
    base = dict(zip(wire.CHANNELS, MEANS, strict=True))
    model = warm(base)
    for t in range(256, 280):
        if t in (256, 279):
            event = model.step(base | {"tj_c": 52}, ts_boottime=t)
            assert event and event["event_kind"] == "impulse"
        else:
            assert model.step(base, ts_boottime=t) is None


def test_subthreshold_drift_needs_more_than_an_isolated_sample():
    model = limb.EdgeInnovationFilter()
    for tick, row in enumerate(stream(277, 512, 0)):
        model.step({"cpu_c": row["cpu_c"]}, ts_boottime=tick)
    before = model.to_state_dict()
    control = limb.EdgeInnovationFilter.from_state_dict(before)
    for t in range(512, 528):
        assert control.step({"cpu_c": 47 if t == 512 else 46}, ts_boottime=t) is None
    events = [
        e["event_kind"] for t in range(512, 528) if (e := model.step({"cpu_c": 47}, ts_boottime=t))
    ]
    assert events == ["regime_shift"]


def test_permanent_shift_goes_quiet_and_next_step_is_distinct():
    model = warm({"VDD_IN_mw": 4000})
    events = {}
    for t in range(256, 2304):
        value = 6500 if t < 1280 else 7000
        event = model.step({"VDD_IN_mw": value}, ts_boottime=t)
        if event:
            events[t] = event["event_kind"]
    assert events == {256: "impulse", 257: "regime_shift", 1280: "impulse", 1281: "regime_shift"}
    assert model.suppressed == 0


def test_recovery_after_quieter_regime_retains_original_uncertainty():
    model = limb.EdgeInnovationFilter()
    for t, row in enumerate(stream(84, 512, 0)):
        model.step({"cpu_c": row["cpu_c"]}, ts_boottime=t)
    for t in range(512, 4608):
        model.step({"cpu_c": 55}, ts_boottime=t)
    assert model.step({"cpu_c": 46}, ts_boottime=4608)["event_kind"] == "impulse"
    assert model.step({"cpu_c": 46}, ts_boottime=4609)["event_kind"] == "recovery"


def test_preupdate_residuals_energy_digest_and_detached_signature():
    model = limb.EdgeInnovationFilter()
    for tick, values in enumerate(stream(123, 512, 0.8)):
        model.step(values, ts_boottime=tick)
    prior = model.to_state_dict()
    assert len(prior["channels"]) == 13
    assert 0.5 < prior["channels"]["cpu_c"]["rho"] < 1
    values["cpu_c"] += 12
    event = model.step(values, ts_boottime=512.25)
    assert set(event) == {
        "schema_version",
        "provenance",
        "boot_id",
        "seq",
        "ts_boottime",
        "channel_residuals",
        "joint_innovation",
        "event_kind",
        "baseline_shift_summary",
        "state_sha256",
    }
    assert event["event_kind"] == "impulse" and event["baseline_shift_summary"] == {}
    assert event["schema_version"] == "jetson_innovation.v0" and event["provenance"] == "SENSED"
    assert event["seq"] == prior["seq"] + 1 and event["ts_boottime"] == 512.25
    energy = 0.0
    for k, state in prior["channels"].items():
        predicted = state["level"] + state["rho"] * (state["previous"] - state["level"])
        residual = values[k] - predicted
        assert event["channel_residuals"][k] == pytest.approx(residual)
        energy += residual**2 / state["variance"]
    assert event["joint_innovation"] == pytest.approx(energy)
    assert event["state_sha256"] == hashlib.sha256(canonical(model.to_state_dict())).hexdigest()
    # No key in the estimator or checkpoint, no change to the Phase 1/2 contract.
    key = bytes(range(32))
    assert limb.sign_innovation(event, key) == hmac.digest(key, canonical(event), "sha256").hex()
    assert event["boot_id"] == prior["boot_id"]
    assert limb.verify_innovation(event, limb.sign_innovation(event, key), key)
    with pytest.raises(ValueError):
        limb.sign_innovation(event, b"short")
    with pytest.raises(ValueError):
        wire.sign_envelope(event, key)
    assert len(canonical(event)) < 2048


def test_only_bounded_numeric_cues_can_be_signed():
    model = warm({"cpu_c": 45})
    event = model.step({"cpu_c": 65}, ts_boottime=256)
    key = bytes(range(32))
    for patch in (
        {"text": "raw"},
        {"provenance": "OTHER"},
        {"seq": True},
        {"ts_boottime": -1},
        {"event_kind": "command"},
        {"channel_residuals": {}},
        {"channel_residuals": {"cpu_c": {"nested": "command"}}},
        {"channel_residuals": {"bad name": 0}},
        {"channel_residuals": {"cpu_c": False}},
        {"channel_residuals": {str(i): 1 for i in range(model.MAX_CHANNELS + 1)}},
        {"joint_innovation": -2},
        {"joint_innovation": math.inf},
        {"baseline_shift_summary": {"cpu_c": 2}},
        {"event_kind": "recovery", "baseline_shift_summary": {"gpu_c": 2}},
        {"state_sha256": "x" * 64},
    ):
        with pytest.raises(ValueError):
            limb.sign_innovation(event | patch, key)
    shift = model.step({"cpu_c": 65}, ts_boottime=257)
    assert limb.sign_innovation(shift, key) == hmac.digest(key, canonical(shift), "sha256").hex()


def test_scale_adapts_without_sensor_rules():
    quiet, noisy = limb.EdgeInnovationFilter(), limb.EdgeInnovationFilter()
    for tick, values in enumerate(stream(44, 512, 0)):
        x = values["gpu_c"] - 44
        quiet.step({"sensor": x}, ts_boottime=tick)
        noisy.step({"sensor": 10 * x}, ts_boottime=tick)
    assert quiet.step({"sensor": 3}, ts_boottime=512)["event_kind"] == "impulse"
    assert noisy.step({"sensor": 3}, ts_boottime=512) is None


def test_learns_noise_after_a_flat_start():
    model = warm({"fan_pwm": 0})
    rng = random.Random(2026)
    for t in range(256, 768):
        model.step({"fan_pwm": 90 + rng.gauss(0, 2)}, ts_boottime=t)
    before = model.to_state_dict()
    for t in range(768, 1768):
        model.step({"fan_pwm": 90 + rng.gauss(0, 2)}, ts_boottime=t)
    after = model.to_state_dict()
    assert 1 < after["channels"]["fan_pwm"]["variance"] < 9
    assert after["seq"] + after["suppressed"] - before["seq"] - before["suppressed"] < 10


def test_quantized_alternation_after_flat_start():
    model = warm({"fan_pwm": 96})
    for t in range(256, 768):
        model.step({"fan_pwm": 96 + (-1) ** t}, ts_boottime=t)
    count = model.seq + model.suppressed
    for t in range(768, 1768):
        model.step({"fan_pwm": 96 + (-1) ** t}, ts_boottime=t)
    assert model.seq + model.suppressed == count


def test_gaps_discovery_and_bounded_churn():
    model = warm({"cpu_c": 45, "fan_pwm": 0})
    for t, bad in enumerate((None, math.nan, math.inf, -math.inf, True, 10**400), 256):
        assert model.step({"fan_pwm": bad, "cpu_c": 45}, ts_boottime=t) is None
    event = model.step({"cpu_c": 52, "fan_pwm": 1, "freq_hz": 900}, ts_boottime=262)
    assert event["channel_residuals"] == {"cpu_c": 7}
    assert model.step({}, ts_boottime=263) is None
    for i in range(264, 520):
        assert model.step({"freq_hz": 900, f"aux_{i}": i}, ts_boottime=i) is None
    assert len(model.to_state_dict()["channels"]) <= model.MAX_CHANNELS
    event = model.step({"freq_hz": 1200}, ts_boottime=520)
    assert event["channel_residuals"] == {"freq_hz": 300}
    assert math.isfinite(event["joint_innovation"])
    state = model.to_state_dict()
    for t in (math.nan, math.inf, -1, True):
        with pytest.raises(ValueError):
            model.step({"freq_hz": 0}, ts_boottime=t)
        assert model.to_state_dict() == state


def test_gap_keeps_first_returning_value_as_ar_lag():
    model = limb.EdgeInnovationFilter()
    for t, values in enumerate(stream(210, 512, 0.8)):
        model.step(values, ts_boottime=t)
    model.step({}, ts_boottime=512)
    assert model.step({"cpu_c": 46.5}, ts_boottime=513) is None
    prior = model.to_state_dict()["channels"]["cpu_c"]
    event = model.step({"cpu_c": 55}, ts_boottime=514)
    expected = 55 - (prior["level"] + prior["rho"] * (46.5 - prior["level"]))
    assert event["channel_residuals"]["cpu_c"] == pytest.approx(expected)


def test_discovery_burst_preserves_active_sensors_deterministically():
    model = warm({"tj_c": 45})
    control = limb.EdgeInnovationFilter.from_state_dict(model.to_state_dict())
    rows = {f"aux_{i}": i for i in range(2 * model.MAX_CHANNELS)} | {"tj_c": 55}
    event = model.step(rows, ts_boottime=256)
    assert event["channel_residuals"] == {"tj_c": 10}
    assert control.step(dict(reversed(rows.items())), ts_boottime=256) == event
    assert len(model.to_state_dict()["channels"]) == model.MAX_CHANNELS


def test_clock_replay_and_rollback_break_false_confirmation():
    model = warm({"load1": 2})
    assert model.step({"load1": 7}, ts_boottime=256)["event_kind"] == "impulse"
    prior = model.to_state_dict()
    assert model.step({"load1": 7}, ts_boottime=256) is None
    assert model.to_state_dict() == prior
    restored = limb.EdgeInnovationFilter.from_state_dict(prior)
    assert restored.step({"load1": 7}, ts_boottime=0.1) is None
    assert restored.to_state_dict()["channels"]["load1"]["pending"] is None
    assert restored.tokens == prior["tokens"]


def test_empty_sample_counts_once_and_never_earns_transmission_credit():
    model = warm({"cpu_c": 46})
    model.step({"cpu_c": 60}, ts_boottime=256)
    balance = model.tokens
    assert model.step({"cpu_c": math.nan}, ts_boottime=257) is None
    after_gap = model.to_state_dict()
    assert after_gap["tokens"] == balance
    assert model.step({}, ts_boottime=257) is None
    assert model.to_state_dict() == after_gap
    assert model.step({"cpu_c": 60}, ts_boottime=258) is None


def test_adaptive_budget_under_storm_and_quiet_refill():
    base = dict.fromkeys(wire.CHANNELS, 0)
    model = warm(base)
    # Repeated two-tick steps keep offering work even after noise-scale adaptation.
    sent = 0
    for tick in range(256, 2256):
        sample = base | {wire.CHANNELS[(tick // 2) % 13]: 1 + tick // 2}
        sent += model.step(sample, ts_boottime=tick) is not None
    state = model.to_state_dict()
    print(f"storm sent={sent} suppressed={state['suppressed']} ticks=2000")
    assert 0 < sent < 0.05 * 2000
    assert state["suppressed"] + sent == 2000
    # Ablate only learned pressure. Equal cadence, balance and sensory evidence.
    control = limb.EdgeInnovationFilter.from_state_dict(state | {"pressure": 0.0})
    for tick in range(2256, 2264):
        control.step(base, ts_boottime=tick)
        model.step(base, ts_boottime=tick)
    assert control.tokens > model.tokens
    for tick in range(2264, 2512):
        model.step(base, ts_boottime=tick)
    rested = model.to_state_dict()
    assert rested["pressure"] < state["pressure"]
    assert rested["tokens"] > state["tokens"]
    assert model.step(base | {"tj_c": 1e4}, ts_boottime=2512)["event_kind"] == "impulse"


def test_long_pause_does_not_disable_refill():
    model = warm({"load1": 1})
    for t in range(256, 320):
        model.step({"load1": 1 + (t // 2) % 2}, ts_boottime=t)
    assert model.tokens < 1 and model.suppressed > 0
    for t in range(320, 420):
        model.step({"load1": 2}, ts_boottime=t + 86400)
    assert model.step({"load1": 8}, ts_boottime=86400 + 420)["event_kind"] == "impulse"


def test_random_noise_storm_learns_volatility():
    model = warm(dict(zip(wire.CHANNELS, MEANS, strict=True)))
    counts = Counter()
    for tick, row in enumerate(stream(640, 2000, 0)):
        before = model.suppressed
        event = model.step(row, ts_boottime=256 + tick / 100)
        counts["emitted"] += bool(event)
        counts["dropped"] += model.suppressed - before
        if tick >= 1000:
            counts["late"] += bool(event) + model.suppressed - before
    print(f"Gaussian storm over flat calibration={dict(counts)} ticks=2000")
    assert counts["emitted"] < 0.05 * 2000
    assert counts["dropped"] > 0
    assert counts["late"] < 10


def test_exact_restart_mid_candidate_and_during_throttling(tmp_path):
    path = tmp_path / "edge.json"
    base = dict.fromkeys(wire.CHANNELS, 1)
    model = warm(base)
    assert model.step(base | {"cpu_c": 7}, ts_boottime=256)["event_kind"] == "impulse"
    for start in (257, 357):
        if start == 357:
            assert model.tokens < 1
        model.save(path)
        original = path.read_bytes()
        restored = limb.EdgeInnovationFilter.load(path)
        assert canonical(restored.to_state_dict()) == canonical(model.to_state_dict())
        restored.save(path)
        assert path.read_bytes() == original
        for t in range(start, start + 100):
            row = base | {wire.CHANNELS[(t // 2) % 13]: t // 2}
            if t < 300:
                row["cpu_c"] = 7
            expected = model.step(row, ts_boottime=t)
            if t == 257:
                assert expected["event_kind"] == "regime_shift"
            actual = restored.step(dict(reversed(row.items())), ts_boottime=t)
            assert canonical(actual) == canonical(expected)
        assert model.to_state_dict()["suppressed"] > 0
        assert canonical(restored.to_state_dict()) == canonical(model.to_state_dict())


def test_exact_restart_with_learned_ar_moments(tmp_path):
    model = limb.EdgeInnovationFilter()
    path = tmp_path / "moments.json"
    events = []
    for t, row in enumerate(stream(260, 800, 0.75)):
        if t == 400:
            model.save(path)
            restored = limb.EdgeInnovationFilter.load(path)
            assert canonical(restored.to_state_dict()) == canonical(model.to_state_dict())
        if 450 <= t < 700:
            row["gpu_c"] += 8
        event = model.step(row, ts_boottime=t)
        if t >= 400:
            assert canonical(restored.step(row, ts_boottime=t)) == canonical(event)
            if event:
                events.append(event["event_kind"])
    assert {"regime_shift", "recovery"} <= set(events)
    assert canonical(restored.to_state_dict()) == canonical(model.to_state_dict())


def test_reject_impossible_state_even_with_matching_checksum(tmp_path):
    model = warm({"load1": 1})
    path = tmp_path / "bad.json"
    for patch in (
        {"level": 1e200},
        {"previous": 1e200},
        {"variance": -1},
        {"excursion": 1},
        {"excursion": -1, "excursion_support": 2},
        {"excursion": 1, "excursion_support": True},
        {"excursion": 1, "excursion_support": 1},
        {"excursion": 1, "excursion_support": 257},
        {"excursion_support": 2},
        {"power": 1, "cross": 2},
        {"rho": 8},
        {"seen": False},
        {"tail_mass": 2},
    ):
        state = model.to_state_dict()
        state["channels"]["load1"].update(patch)
        digest = hashlib.sha256(canonical(state)).hexdigest()
        path.write_bytes(canonical({"state": state, "sha256": digest}))
        with pytest.raises(ValueError):
            limb.EdgeInnovationFilter.load(path)


def test_atomic_checkpoint_order_failure_and_corruption(tmp_path, monkeypatch):
    path = tmp_path / "edge.json"
    model = warm({"load1": 0})
    calls = []
    fsync, replace = os.fsync, os.replace

    def sync(fd):
        calls.append("directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        fsync(fd)

    def rename(src, dst):
        assert Path(src).parent == Path(dst).parent == tmp_path
        calls.append("rename")
        replace(src, dst)

    def interrupted(src, dst):
        raise OSError("power interrupted")

    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(os, "replace", rename)
    model.save(path)
    assert calls == ["file", "rename", "directory"]
    known = path.read_bytes()
    model.step({"load1": 12}, ts_boottime=256)
    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        model.save(path)
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == known
    assert limb.EdgeInnovationFilter.load(path).to_state_dict()["seq"] == 0
    path.write_bytes(known.replace(b"load1", b"load2"))
    with pytest.raises(ValueError):
        limb.EdgeInnovationFilter.load(path)
    path.write_bytes(known[:20])
    with pytest.raises(ValueError):
        limb.EdgeInnovationFilter.load(path)


def test_cpu_p95_per_native_tick():
    model = limb.EdgeInnovationFilter()
    durations, emissions = [], []
    for t, values in enumerate(stream(100, 4000)):
        if t >= 256 and t % 50 == 0:
            values[wire.CHANNELS[3 + (t // 50) % 6]] += 10
        start = time.perf_counter_ns()
        event = model.step(values, ts_boottime=t)
        durations.append(time.perf_counter_ns() - start)
        if event:
            emissions.append(durations[-1])
    assert len(emissions) >= 50
    for name, timings in (("all", durations), ("emitted", emissions)):
        p95 = sorted(timings)[math.ceil(0.95 * len(timings)) - 1]
        print(f"CPU {name} p95={p95} ns ticks={len(timings)} channels={len(wire.CHANNELS)}")
        assert p95 < 500_000


def quantized_idle(seed, ticks):
    """Synthetic native units. Independent holds and occasional long shared plateaus."""
    rng = random.Random(seed)
    row = {}
    for t in range(ticks):
        if t % 997 < 640:
            if t % 5 == 0:
                row["load1"] = rng.randrange(6) / 100
            if t % 7 == 0:
                row["ram_pct"] = 40 + rng.randrange(7) * 0.003
            if t % 31 == 0:
                row["fan_pwm"] = 9 * rng.randrange(2)
            if t % 11 == 0:
                row["VDD_SOC_mw"] = 1080 + 40 * rng.randrange(3)
            row["VDD_IN_mw"] = 5600 + 10 * rng.randrange(-4, 5)
            row["cpu_c"] = 46 + 0.25 * rng.randrange(-1, 2)
        yield row.copy()


@pytest.mark.parametrize("seed,flat_start", [(1729, 0), (0, 256)])
def test_quantized_idle_no_variance_collapse(seed, flat_start):
    model = limb.EdgeInnovationFilter()
    ticks = 10_000
    peak = 0
    for t, row in enumerate(quantized_idle(seed, ticks)):
        if t == 0:
            base = row
        event = model.step(base if t < flat_start else row, t)
        if event:
            peak = max(peak, event["joint_innovation"])
    print(f"quantized idle sent={model.seq} suppressed={model.suppressed} {ticks=} {peak=}")
    assert (model.seq + model.suppressed) / ticks < 0.005
    assert peak < 1e9


@pytest.mark.parametrize("name,jump", [("VDD_IN_mw", 2500), ("cpu_c", 15), ("load1", 2)])
def test_quantized_shocks_and_returns(name, jump):
    trials = 20
    hits = Counter()
    peak = 0
    for seed in range(trials):
        model = limb.EdgeInnovationFilter()
        found = set()
        for t, row in enumerate(quantized_idle(seed, 1160)):
            if t == 980:
                control = limb.EdgeInnovationFilter.from_state_dict(model.to_state_dict())
            if 980 <= t < 990:
                assert control.step(row, t) is None
            if 980 <= t < 1100:
                # Start on the plateau, then resume normal ripple before returning.
                row[name] += jump * (min(1, (t - 979) / 10) if name == "cpu_c" else 1)
            event = model.step(row, t)
            if not event:
                continue
            peak = max(peak, event["joint_innovation"])
            kind = event["event_kind"]
            shift = event["baseline_shift_summary"].get(name, 0)
            if 980 <= t < 990 and kind == "impulse" and event["channel_residuals"][name] > 0:
                found.add(kind)
            if 980 <= t < 996 and kind == "regime_shift" and shift > 0:
                found.add(kind)
            if 1100 <= t < 1116 and kind == "recovery" and shift < 0:
                found.add(kind)
        hits.update(found)
    print(f"quantized {name} {trials=} hits={dict(hits)} {peak=}")
    assert peak < 1e9
    for kind in ("impulse", "regime_shift", "recovery"):
        assert hits[kind] / trials >= 0.95


@pytest.mark.parametrize("step", [0.003, 9, 40])
def test_learned_quantum_survives_plateau_and_restart(tmp_path, step):
    model = limb.EdgeInnovationFilter()
    for t in range(400):
        assert model.step({"x": step if t == 1 else 0}, t) is None
    path = tmp_path / "idle.json"
    model.save(path)
    original = path.read_bytes()
    restored = limb.EdgeInnovationFilter.load(path)
    restored.save(path)
    assert path.read_bytes() == original
    for t in range(400, 720):
        assert restored.step({"x": step if t < 410 else 2 * step}, t) is None
    assert restored.suppressed == 0
    state = restored.to_state_dict()
    assert state["schema_version"] == "jetson_innovation_state.v2"
    row = state["channels"]["x"]
    assert row["quantum"] == step
    for invalid in (-1, True, math.nan, math.inf, 1e101, None):
        with pytest.raises(ValueError):
            limb.EdgeInnovationFilter.from_state_dict(
                state | {"channels": {"x": row | {"quantum": invalid}}}
            )


@pytest.mark.parametrize("base,new", [(5600, 8100), (0, 1), (-9e99, 9e99)])
def test_first_step_after_constant_calibration_has_bounded_energy(base, new):
    keys = range(limb.EdgeInnovationFilter.MAX_CHANNELS)
    model = warm({str(k): base for k in keys}, 128)
    for t, kind in enumerate(("impulse", "regime_shift"), 128):
        event = model.step({str(k): new for k in keys}, t)
        assert event["event_kind"] == kind
        assert 0 < event["joint_innovation"] < 1e9


@pytest.mark.parametrize("duration", [1, 32])
def test_repeated_exact_returns_teach_resolution_after_flat_warmup(duration):
    model = warm({"x": 0})
    for t in range(256, 1280):
        model.step({"x": 9 if t % 64 < duration else 0}, t)
    assert model.seq + model.suppressed <= 8
    assert model.channels["x"].quantum == 9
    assert model.step({"x": 90}, 1280)["event_kind"] == "impulse"


def test_flat_start_then_new_quantized_operating_range():
    model = warm({"x": 0})
    for t in range(256, 1256):
        # The new idle levels never return to the initial operating point.
        model.step({"x": 100 + (t // 16) % 3}, t)
    assert model.seq + model.suppressed <= 10
    assert model.channels["x"].quantum == 1
    assert model.step({"x": 200}, 1256)["event_kind"] == "impulse"


@pytest.mark.parametrize("hold,early_step", [(2, 0), (32, 1)])
def test_recurring_plateaus_can_establish_coarser_resolution(hold, early_step):
    model = limb.EdgeInnovationFilter()
    for t in range(256):
        model.step({"x": early_step if t == 1 else 0}, t)
    for t in range(256, 10_256):
        model.step({"x": 9 * ((t // hold) % 2)}, t)
    assert model.seq + model.suppressed < 50
    assert model.step({"x": 90}, 10_256)["event_kind"] == "impulse"
