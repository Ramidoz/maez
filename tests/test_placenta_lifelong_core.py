"""Offline, anonymous streams only. No runner, acquisition, or service imports."""

import ast
import importlib.util
import hashlib
import json
import math
import struct
from pathlib import Path
import subprocess
import sys
import time
import unittest

import numpy as np
from numpy.testing import assert_allclose, assert_array_equal


MODULE = Path(__file__).resolve().parents[1] / "core/plastic/placenta_lifelong_core.py"
KEYS = set(
    "ticks regime channels arrived coverage coupling self_effect coupled_excess uncoupled_excess "
    "innovation uncertainty cal_bias coupled_supported uncoupled_supported".split()
)


def leaf():
    spec = importlib.util.spec_from_file_location("organ", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stream(n, seed=83):
    rng = np.random.default_rng(seed)
    state = np.zeros(2)
    for t in range(n):
        dt = rng.uniform(0.8, 1.2)
        u = rng.uniform(size=2)
        state += -np.expm1(-dt) * (u - state)
        y = np.r_[state + rng.normal(0, 0.012, 2), rng.standard_t(3), rng.normal(), 2.0]
        if t % 7 == 0:
            y[2] = np.nan
        yield u, dt, y


class TestLifelong(unittest.TestCase):
    def setUp(self):
        self.assertTrue(MODULE.is_file(), "lifelong core is missing")
        self.lib = leaf()
        self.new = self.lib.LifelongBodyCore

    def trained(self):
        core = self.new(n_channels=5, n_actions=2, fit_cadence=96, workspace_capacity=384)
        for row in stream(480):
            core.observe(*row)
        return core

    def test_leaf_and_audit(self):
        tree = ast.parse(MODULE.read_text())
        names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.extend(x.name for x in node.names)
            if isinstance(node, ast.ImportFrom):
                names.append(node.module)
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                self.assertNotRegex(
                    node.value.lower(),
                    r"(/proc|hwmon|diskstats|/sys|coretemp|reopen|thermal|celsius|torch|qwen|gpu|cpu|maez)",
                )
        self.assertTrue(all(n.split(".")[0] in sys.stdlib_module_names | {"numpy"} for n in names))
        self.assertIsInstance(self.lib.CONSTANT_AUDIT, dict)
        self.assertTrue(self.lib.CONSTANT_AUDIT)
        self.assertIn("lag", self.lib.CONSTANT_AUDIT["structure"])
        self.assertIn("[0, 1]", self.lib.CONSTANT_AUDIT["structure"])

    def test_support_availability_and_validation(self):
        m = self.new(n_channels=2, n_actions=2, fit_cadence=12)
        self.assertEqual(set(m.snapshot()), KEYS)
        self.assertEqual(m.snapshot()["ticks"], 0)
        self.assertTrue(math.isnan(m.snapshot()["cal_bias"]))
        for key in ("self_effect", "coupling", "coupled_excess", "uncoupled_excess", "innovation"):
            self.assertTrue(math.isnan(m.snapshot()[key]))
        for t in range(50):
            s = m.observe([0.5, 0.5], 1.0, [t % 2, np.nan])
            self.assertFalse(s["coupled_supported"])
            self.assertTrue(math.isnan(s["coupled_excess"]))
        self.assertEqual(s["coverage"], 0.5)
        self.assertTrue(s["uncoupled_supported"])
        missing = m.observe([0, 0], 1, [np.nan, np.nan])
        self.assertEqual(missing["arrived"], 0)
        self.assertTrue(math.isnan(missing["innovation"]))
        before = m.state_bytes()
        for bad in [
            ([0], 1, [1, 2]),
            ([0, 1], 0, [1, 2]),
            ([np.nan, 0], 1, [1, 2]),
            ([0, 1], np.inf, [1, 2]),
            ([0, 1], 1, [1]),
        ]:
            with self.assertRaises(ValueError):
                m.observe(*bad)
        with self.assertRaises(ValueError):
            m.predict_model("invalid", [0, 1], 1)
        self.assertEqual(m.state_bytes(), before)

    def test_read_only_forecast_precedes_evidence_and_gap(self):
        m = self.trained()
        before = m.state_bytes()
        u = [0.3, 0.6]
        for name in ("P", "B", "A", "bma"):
            loc, scale = m.predict_model(name, u, 86400)
            self.assertTrue(np.isfinite([loc, scale]).all())
            self.assertTrue((scale > 0).all())
        assert_array_equal(m.predict_next(u, 86400), (loc, scale))
        self.assertEqual(m.state_bytes(), before)
        s = m.observe(u, 86400, loc)
        self.assertAlmostEqual(s["innovation"], 0.0)
        self.assertEqual(s["ticks"], 481)
        self.assertTrue(np.isfinite(list(s.values())).all())

    def test_affine_clock_and_permutation(self):
        opts = dict(n_channels=5, n_actions=2, fit_cadence=80, workspace_capacity=240)
        a, b = self.new(**opts), self.new(**opts)
        perm = [3, 0, 2, 4, 1]
        mult = np.array([1e-6, -4.0, 1e6, 8.0, 0.5])
        shift = np.array([1e-5, 200.0, 73.0, 0.0, 0.0])
        for i, (u, dt, y) in enumerate(stream(340)):
            if i > 80 and i % 13 == 0:
                for model in ("P", "B", "A", "bma"):
                    loc, sc = a.predict_model(model, u, dt)
                    other, sd = b.predict_model(model, u[::-1], 1000 * dt)
                    assert_allclose((other - shift) / mult, loc[perm], atol=1e-8)
                    assert_allclose(sd / abs(mult), sc[perm], atol=1e-8)
            sa = a.observe(u, dt, y)
            sb = b.observe(u[::-1], dt * 1000, y[perm] * mult + shift)
        for k in KEYS:
            assert_allclose(sa[k], sb[k], atol=1e-8)

    def test_duplicate_channels_do_not_vote_twice(self):
        a = self.new(n_channels=5, n_actions=2, fit_cadence=80)
        b = self.new(n_channels=8, n_actions=2, fit_cadence=80)
        for i, (u, dt, y) in enumerate(stream(260)):
            sa = a.observe(u, dt, y)
            sb = b.observe(u, dt, np.r_[y, y[0], 4 * y[0], 5 - 2 * y[2]])
            if i % 9 == 0 or i > 235:
                for k in ("coupled_excess", "uncoupled_excess", "coupling", "cal_bias"):
                    assert_allclose(sa[k], sb[k], atol=1e-8, err_msg=f"{i}:{k}")
        self.assertTrue(sa["coupled_supported"])

    def test_coupling_and_competition_generalize(self):
        m = self.trained()
        err = []
        weights = []
        for u, dt, y in stream(120, seed=71):
            means = [m.predict_model(model, u, dt)[0] for model in ("P", "B", "A", "bma")]
            err.append(np.square(np.array(means)[:, :2] - y[:2]))
            m.observe(u, dt, y)
            weights.append(m.action_weights)
        p, b, a, combined = np.mean(err, axis=(0, 2))
        self.assertLess(combined, min(p, b) * 0.4)
        self.assertLess(a, b * 0.4)
        c = np.mean(weights, axis=0)
        self.assertGreater(min(c[:2]), 0.75)
        self.assertLess(max(c[2:4]), 0.25)
        self.assertGreater(m.snapshot()["coupling"], 0.0)
        self.assertLess(m.snapshot()["coupling"], 1.0)

    def test_step_outlier_distinction(self):
        m = self.trained()
        u = [0.5, 0.5]
        for i in range(45):
            m.observe(u, 1, [0.5, 0.5, 1e10 if i == 20 else 0.0, 0.0, 19.0])
            loc, sc = m.predict_next(u, 1)
            self.assertTrue(np.isfinite([loc, sc]).all())
            self.assertLess(abs(loc[0] - 0.5), 0.2)
            if i > 3:
                self.assertLess(abs(loc[4] - 19.0), 0.1)
        self.assertLess(m.snapshot()["coupled_excess"], 0.5)
        self.assertLess(m.snapshot()["uncoupled_excess"], 0.5)

    def test_repeated_displacement_moves_even_the_stationary_candidate(self):
        # Model switching must not re-inject yesterday's level indefinitely.
        m = self.new(n_channels=3, n_actions=2, fit_cadence=120)
        rng = np.random.default_rng(38)
        v = 0.0
        for i in range(240):
            u = rng.uniform(size=2)
            v = 0.9 * v + rng.normal()
            m.observe(u, 1.0, [v, float(i % 33 == 0), rng.normal()])
        for _ in range(6):
            m.observe([0, 1], 1.0, [1e6, 5.0, 1e6])
        path = m.predict_horizon([[0, 1]] * 8, [1.0] * 8)
        self.assertLess(np.max(abs(path[:, [0, 2]] - 1e6)), 10.0)

    def test_quantization_cannot_buy_evidence_for_sub_bin_accuracy(self):
        m = self.new(n_channels=1, n_actions=2, fit_cadence=120)
        rng = np.random.default_rng(38)
        for i in range(240):
            m.observe(rng.uniform(size=2), 1.0, [float(i % 33 == 0)])
        self.assertLess(m.action_weights[0], 0.5)

    def test_scale_before_first_fit_after_first_change(self):
        a = self.new(n_channels=1, n_actions=1)
        b = self.new(n_channels=1, n_actions=1)
        for x in (3.0, 4.0, 6.0):
            p = a.observe([0], 1.0, [x])
            q = b.observe([0], 1.0, [15.0 - 5 * x])
        self.assertAlmostEqual(p["innovation"], q["innovation"])
        self.assertAlmostEqual(a.predict_next([0], 1)[1][0] * 5, b.predict_next([0], 1)[1][0])

    def test_unprecedented_spike_in_previously_gaussian_stream(self):
        m = self.trained()
        u = [0.5, 0.5]
        m.observe(u, 1, [1e12, 0.5, 0.0, 0.0, 2.0])
        self.assertLess(np.linalg.norm(m._state), 10.0)
        self.assertLess(abs(m.predict_model("A", u, 1)[0][1] - 0.5), 0.3)

    def test_spike_in_fit_prefix_does_not_poison_regression(self):
        m = self.new(n_channels=5, n_actions=2, fit_cadence=120)
        for i, (u, dt, y) in enumerate(stream(240)):
            if i == 76:
                y[0] = 1e10
            m.observe(u, dt, y)
        point, scale = m.predict_model("A", [0.5, 0.5], 1.0)
        self.assertLess(abs(point[0] - 0.5), 0.2)
        self.assertLess(scale[0], 0.2)
        self.assertGreater(m.action_weights[0], 0.75)

    def test_recurring_rare_exposures_are_not_treated_as_outliers(self):
        rng = np.random.default_rng(549)
        m = self.new(n_channels=3, n_actions=8, fit_cadence=240)
        state = 0.0
        errors = []
        for t, u in enumerate(np.eye(8)[rng.integers(8, size=600)]):
            state += -np.expm1(-1.0) * (u[0] - state)
            y = np.array([u[0], state, u[1] + u[2]]) + 0.01 * rng.normal(size=3)
            if t >= 480:
                errors.append(m.predict_next(u, 1.0)[0] - y)
            m.observe(u, 1.0, y)
        self.assertGreater(min(m.action_weights), 0.75)
        self.assertLess(np.max(np.mean(np.square(errors), axis=0)), 0.01)

    def test_intermittent_arrivals_have_their_own_intervals(self):
        m = self.new(n_channels=1, n_actions=1, fit_cadence=64)
        for j in range(257):
            snap = m.observe([0.0], 1.0, [np.nan if j % 2 else float(j // 2)])
        self.assertTrue(snap["uncoupled_supported"])
        self.assertAlmostEqual(m.predict_model("B", [0.0], 2.0)[0][0], 129.0)
        m.observe([0.0], 1.0, [np.nan])
        self.assertAlmostEqual(m.predict_model("B", [0.0], 1.0)[0][0], 129.0)

    def test_action_support_requires_observed_exposure_variation(self):
        m = self.new(n_channels=1, n_actions=1, fit_cadence=64)
        for j in range(258):
            snap = m.observe([j % 3 == 0], 1.0, [float(j % 5) if j % 3 else np.nan])
        self.assertTrue(snap["uncoupled_supported"])
        self.assertFalse(snap["coupled_supported"])
        self.assertTrue(math.isnan(snap["coupled_excess"]))

    def test_ambient_filter_is_blind_to_actions(self):
        a = self.new(n_channels=5, n_actions=2, fit_cadence=80)
        b = self.new(n_channels=5, n_actions=2, fit_cadence=80)
        for u, dt, y in stream(221):
            a.observe(u, dt, y)
            b.observe([0.0, 0.0], dt, y)
        assert_allclose(
            a.predict_model("B", [1, 0], 1), b.predict_model("B", [0, 0], 1), atol=1e-13
        )

    def test_busy_ambient_vs_unexpected_driven_excess(self):
        base = self.trained().state_bytes()

        def scores(offset):
            m = self.new.from_state_bytes(base)
            shots = []
            for u, dt, y in stream(28, seed=95):
                s = m.observe(u, dt, y + offset)
                shots.append([s["coupled_excess"], s["uncoupled_excess"]])
            return np.mean(shots[-15:], axis=0)

        normal = scores(0)
        ambient = scores([0, 0, 10, 10, 0])
        driven = scores([0.4, 0.4, 0, 0, 0])
        self.assertLess(max(normal), 0.35)
        self.assertGreater(ambient[1], normal[1] + 0.25)
        self.assertLess(ambient[0], normal[0] + 0.15)
        self.assertGreater(driven[0], normal[0] + 0.35)

    def test_switching_posteriors_and_hypothesis_weights(self):
        m = self.trained()
        self.assertIn(0.0, m._hazards)
        self.assertGreater(np.ptp(m._hazards), 0.0)
        self.assertGreater(np.ptp(m._hazard_mass[:, 0]), 0.0)
        assert_allclose(m._hazard_mass.sum(0), 1.0)
        self.assertGreater(np.ptp(m._weights[:, 0]), 0.0)
        assert_allclose(m._weights.sum(0), 1.0)
        self.assertGreater(np.ptp(m._explanations[:, 0]), 0.0)
        assert_allclose(m._explanations.sum(0), 1.0)

    def test_randomized_pit_known_laws_and_shift(self):
        # Uniform ranks make the spread statistic mean-zero for both laws.
        rng = np.random.default_rng(22)
        for quantum in (0.0, 1.0):
            for spread, sign in ((1.0, 0), (0.5, -1), (2.0, 1)):
                y = rng.normal(size=20000) * spread
                if quantum:
                    y = y.round()
                p, _ = self.lib._pit(y, np.full_like(y, np.inf), quantum, rng.random(len(y)))
                score = np.mean(6 * (p - 0.5) ** 2 - 0.5)
                if sign:
                    self.assertGreater(sign * score, 0.1)
                else:
                    self.assertAlmostEqual(score, 0.0, delta=0.01)

    def test_replace_previous_bin_without_double_counting_it(self):
        # Ordered bins have original probabilities .1, .6, .3. Given a change,
        # the outer bins remain in a 1:3 ratio even when the repeat rate is .98.
        rank = self.lib._repeat_pit(
            np.array([0.05, 0.4, 0.85]), 0.1, 0.3, np.array([-1, 0, 1]), 0.98, 0.5
        )
        assert_allclose(rank, [0.0025, 0.495, 0.9925], atol=1e-15, rtol=0)
        # A continuous law has no previous bin. The new atom still exists.
        rank = self.lib._repeat_pit(
            np.array([0.05, 0.1, 0.55]), 0.1, 0.9, np.array([-1, 0, 1]), 0.4, 0.5
        )
        assert_allclose(rank, [0.03, 0.26, 0.73])

    def test_kt_counts_only_prior_observed_transitions_including_prefit(self):
        m = self.new(n_channels=1, n_actions=1, fit_cadence=8, workspace_capacity=16)
        coin = np.random.default_rng(0)
        for v in [0, 1, np.nan, 1, 1, 1, 1, 1] + [1] * 16:
            m.observe([0], 1, [v])
            coin.random()
        # Even after the last change leaves the fit window, a repeat is
        # randomized. There have been 22 pairs, 21 equal and 1 unequal.
        self.assertEqual(m._grid[0], 0)
        p = (21 + 0.5) / 23
        prior = m.snapshot()["cal_bias"]
        # All three locations equal the previous arrival on this flat window.
        u = (1 - p) / 2 + p * coin.random()
        # Seventeen scored ticks (9..25). Only actual scores get EWMA weight.
        gain = (1 / 16) / (1 - (1 - 1 / 16) ** 17)
        expected = prior + (6 * (u - 0.5) ** 2 - 0.5 - prior) * gain
        s = m.observe([0], 1, [1])
        self.assertAlmostEqual(s["cal_bias"], expected, places=12)
        self.assertEqual(m.observe([0], 1, [np.nan])["cal_bias"], s["cal_bias"])

    def test_rare_steps_and_duplicates_preserve_cal_bias(self):
        rng = np.random.default_rng(311)
        a = self.new(n_channels=2, n_actions=1, workspace_capacity=192, fit_cadence=64)
        b = self.new(n_channels=3, n_actions=1, workspace_capacity=192, fit_cadence=64)
        scores = []
        x = 0
        for t in range(1600):
            if t == 1 or rng.random() < 0.01:
                x += rng.choice([-1, 1])
            y = rng.normal()
            s = a.observe([0], 1, [x, y])
            q = b.observe([0], 1, [y, 3 - 2 * x, x])
            assert_allclose(s["cal_bias"], q["cal_bias"], atol=1e-11)
            scores.append(s["cal_bias"])
        self.assertLess(abs(np.mean(scores[400:])), 0.05)

    def test_rare_step_cold_start_has_no_privileged_first_coin(self):
        rng = np.random.default_rng(83)
        y = np.cumsum((rng.uniform(size=1800) < 0.01) * rng.choice([-1.0, 1.0], size=1800))
        for seed in (1, 2):
            m = self.new(n_channels=1, n_actions=1, seed=seed)
            scores = [m.observe([0], 1, [x])["cal_bias"] for x in y]
            with self.subTest(seed=seed):
                self.assertLess(abs(np.mean(scores[600:])), 0.05)

    def test_discrete_spread_recovers_after_change_burst(self):
        rng = np.random.default_rng(529)
        jumps = rng.uniform(size=2048) < 0.01
        jumps[1] = True
        jumps[768:864] = True
        m = self.new(n_channels=1, n_actions=1, fit_cadence=64, workspace_capacity=128)
        y = np.cumsum(jumps * rng.choice([-1.0, 1.0], size=len(jumps)))
        scores = [m.observe([0], 1, [x])["cal_bias"] for x in y]
        self.assertLess(abs(scores[767]), 0.1)
        self.assertGreater(scores[863], 0.25)
        self.assertLess(abs(scores[-1]), 0.1)

    def test_rounded_tail_mass_is_symmetric_and_nonzero(self):
        z = np.array([-1e10, 1e10])
        rank, mass = self.lib._pit(z, np.full_like(z, np.inf), 1.0, 0.5, tail=0.25)
        assert_allclose(mass, [0.25 / (np.pi * 1e20)] * 2, rtol=1e-8, atol=0.0)
        self.assertAlmostEqual(rank.sum(), 1.0)

    def test_elapsed_time_survives_gap_larger_than_clock_precision(self):
        m = self.new(n_channels=1, n_actions=1, fit_cadence=32)
        for j in range(64):
            m.observe([0.0], 1e22 if j == 37 else 1.0, [float(j % 7)])
        self.assertEqual(m.ticks, 64)
        self.assertTrue(np.isfinite(m.predict_next([0.0], 1.0)).all())

    def test_cal_bias_tracks_current_spread_then_recovers(self):
        m = self.new(n_channels=1, n_actions=1, fit_cadence=128, workspace_capacity=128)
        rng = np.random.default_rng(377)
        normal = rng.normal(size=2048)
        values = normal.copy()
        values[640:720] *= 10
        values[1280:1360] *= 0.05
        bias = np.array([m.observe([0], 1, [y])["cal_bias"] for y in values])
        self.assertLess(abs(bias[639]), 0.1)
        self.assertGreater(bias[719], 0.15)
        self.assertLess(abs(bias[1279]), 0.1)
        self.assertLess(bias[1359], -0.1)
        self.assertLess(abs(bias[-1]), 0.1)
        self.assertTrue((np.abs(bias[128:]) < 1).all())

    def test_nonfinite_calibration_is_unknown(self):
        m = self.trained()
        for key in ("_cal_bias", "_cal_mass"):
            for value in (math.inf, math.nan):
                with self.subTest(key=key, value=value):
                    damaged = self.new.from_state_bytes(m.state_bytes())
                    setattr(damaged, key, value)
                    self.assertTrue(math.isnan(damaged.observe([0, 0], 1, np.zeros(5))["cal_bias"]))

    def test_extreme_step_does_not_silently_score_as_calibrated(self):
        m = self.new(n_channels=1, n_actions=1, fit_cadence=32, workspace_capacity=64)
        for v in [0, 1] + [1] * 94:
            m.observe([0], 1, [v])
        s = m.observe([0], 1, [1e150])
        self.assertTrue(math.isnan(s["cal_bias"]))

    def test_extreme_step_on_tiny_scale_recovers_through_refit(self):
        m = self.new(n_channels=2, n_actions=1, fit_cadence=32, workspace_capacity=64)
        rng = np.random.default_rng(33)
        for i, v in enumerate(rng.normal(size=161) * 1e-12):
            value = 1e150 if i in (96, 97) else v
            s = m.observe([0.0], 1, [value, i % 2])
            if i == 96:
                self.assertTrue(math.isnan(s["cal_bias"]))
            if i == 127:
                self.assertEqual(m._ring[96 % 64, -2], 1e150)
                m = self.new.from_state_bytes(m.state_bytes())
        self.assertTrue(math.isfinite(s["cal_bias"]))
        self.assertTrue(np.isfinite(m.predict_next([0.0], 1)).all())

    def test_overflow_is_local_absence_even_through_refits(self):
        full = self.new(n_channels=2, n_actions=1, fit_cadence=32, workspace_capacity=64)
        missing = self.new.from_state_bytes(full.state_bytes())
        rng = np.random.default_rng(33)
        spikes = {96: 1e300, 99: 1e308, 100: -1e308}
        for i, v in enumerate(rng.normal(size=170) * 1e-12):
            x = spikes.get(i, v)
            a = full.observe([0], 1, [x, i % 2])
            missing.observe([0], 1, [np.nan if i in spikes else x, i % 2])
            if i in spikes:
                self.assertEqual(a["arrived"], 2)
                self.assertTrue(math.isnan(a["cal_bias"]))
                self.assertEqual(full._ring[i % 64, -2], x)
                for field in ("_bank", "_residual", "_explanations", "_state", "_last"):
                    assert_array_equal(getattr(full, field), getattr(missing, field))
            if i >= 96:
                if i not in spikes:
                    self.assertTrue(math.isfinite(a["cal_bias"]))
                pred = full.predict_next([0], 1)
                self.assertTrue(np.isfinite(pred).all())
                assert_allclose(pred, missing.predict_next([0], 1), rtol=1e-12, atol=1e-25)
            if i in (*spikes, 127, 159):
                full = self.new.from_state_bytes(full.state_bytes())

    def test_opposite_extremes_do_not_overflow_sign_or_anchor(self):
        m = self.new(n_channels=2, n_actions=1, fit_cadence=32)
        for i in range(100):
            value = 1e308 if i % 2 else -1e308
            m.observe([0], 1, [value, i % 3])
            self.assertTrue(np.isfinite(m.predict_next([0], 1)).all())
        self.new.from_state_bytes(m.state_bytes())

    def test_subnormal_interval_survives_scoring_and_refit(self):
        m = self.new(n_channels=2, n_actions=1, fit_cadence=32)
        tiny = math.ulp(0.0)
        for i in range(130):
            dt = tiny if i in (69, 70, 95) else 4.0
            y, sd = m.predict_next([0], dt)
            self.assertTrue(np.isfinite([y, sd]).all())
            self.assertTrue((sd > 0).all())
            m.observe([0], dt, [float(i), i % 3])
        self.assertEqual(m.ticks, 130)
        self.new.from_state_bytes(m.state_bytes())

    def test_one_spike_cannot_become_a_long_lived_residual(self):
        for rho, spike in ((0.0, 1e300), (0.9, 1e12)):
            for count in (239, 240):
                with self.subTest(rho=rho, count=count):
                    m = self.new(n_channels=2, n_actions=1, fit_cadence=120, workspace_capacity=480)
                    rng = np.random.default_rng(38)
                    x = 0.0
                    for _ in range(count):
                        x = rho * x + rng.normal()
                        m.observe([0], 1, [x, rng.normal()])
                    m.observe([0], 1, [spike, 0.0])
                    self.assertFalse(m._rate[:, 0].any())
                    for name in ("B", "A"):
                        y = m.predict_model(name, [0], 1)[0]
                        self.assertLess(np.max(abs(y)), 6.0)
                    snap = m.observe([0], 1, [0.0, 0.0])
                    self.assertTrue(math.isfinite(snap["cal_bias"]))
                    for name in ("B", "A", "bma"):
                        y = m.predict_model(name, [0], 1)[0]
                        self.assertLess(np.max(abs(y)), 6.0)
                    self.new.from_state_bytes(m.state_bytes())

    def test_rejects_hash_valid_invalid_array_domains(self):
        good = self.trained().state_bytes()
        for name, index, value in (
            ("_tail", 0, -1.0),
            ("_tail", 0, 0.0),
            ("_tail", 0, 2.0),
            ("_poles", 0, 0.0),
            ("_grid", 0, -1.0),
            ("_allocation", 0, -1.0),
            ("_allocation", Ellipsis, 0.0),
            ("_root", 0, 0.0),
            ("_root", 1, -1.0),
            ("_group", 0, -1),
            ("_group", 1, 5),
            ("_ring", (0, 0), 0.0),
            ("_ring", (1, 0), -1.0),
            ("_ring", (2, 0), math.nan),
            ("_ring", (3, 1), math.nan),
        ):
            with self.subTest(name=name, value=value):
                m = self.new.from_state_bytes(good)
                getattr(m, name)[index] = value
                with self.assertRaises(ValueError):
                    self.new.from_state_bytes(m.state_bytes())
        for name in ("_hazard_mass", "_prior", "_bank", "_weights", "_explanations"):
            for value in (-1.0, 0.0, 1.0):
                with self.subTest(name=name, value=value):
                    m = self.new.from_state_bytes(good)
                    getattr(m, name)[..., 0] = value
                    with self.assertRaises(ValueError):
                        self.new.from_state_bytes(m.state_bytes())
        # Unused ring rows at birth legitimately contain dt=0.
        birth = self.new(n_channels=2, n_actions=1).state_bytes()
        self.assertEqual(self.new.from_state_bytes(birth).state_bytes(), birth)

    def test_rejects_hash_valid_invalid_schema(self):
        blob = self.trained().state_bytes()
        size = hashlib.sha256().digest_size
        header = blob[size : size + len(self.lib._MAGIC)]
        length = struct.unpack_from("<Q", blob, size + len(header))[0]
        start = size + len(header) + 8
        meta = blob[start : start + length]
        arrays = blob[start + length :]

        def rehash(payload):
            return hashlib.sha256(payload).digest() + payload

        for invalid in (header, header + struct.pack("<Q", len(meta)) + b"[]"):
            with self.subTest(truncated=len(invalid)), self.assertRaises(ValueError):
                self.new.from_state_bytes(rehash(invalid))

        def wrong_shape(layout):
            row = next(row for row in layout if row[0] == "_ring")
            row[2].reverse()

        for edit in (
            lambda s, r, l: s.pop("ticks"),
            lambda s, r, l: s.update(extra=1),
            lambda s, r, l: s.update(ticks=True),
            lambda s, r, l: s.update(workspace_capacity=10**16),
            lambda s, r, l: s["_summary"].pop("coverage"),
            lambda s, r, l: s["_summary"].update(arrived="0"),
            lambda s, r, l: s["_summary"].update(ticks=1),
            lambda s, r, l: r["state"].pop("inc"),
            lambda s, r, l: r.update(has_uint32=False),
            lambda s, r, l: l[0].__setitem__(0, "_mystery"),
            lambda s, r, l: l[0].__setitem__(0, l[1][0]),
            lambda s, r, l: wrong_shape(l),
            lambda s, r, l: l[0].__setitem__(1, "<i8"),
            lambda s, r, l: l[0].__setitem__(1, "O"),
            lambda s, r, l: l[0].__setitem__(3, 1),
        ):
            with self.subTest(line=edit.__code__.co_firstlineno):
                sections = json.loads(meta)
                edit(*sections)
                new = json.dumps(sections).encode()
                with self.assertRaises(ValueError):
                    self.new.from_state_bytes(
                        rehash(header + struct.pack("<Q", len(new)) + new + arrays)
                    )

    def test_regime_and_integrity(self):
        m = self.trained()
        b = m.state_bytes()
        for i in [0, len(b) // 2, len(b) - 1]:
            with self.assertRaises(ValueError):
                self.new.from_state_bytes(b[:i] + bytes([b[i] ^ 1]) + b[i + 1 :])
        for invalid in (b[:-1], b + b"!", b""):
            with self.assertRaises(ValueError):
                self.new.from_state_bytes(invalid)
        m.begin_new_regime(n_channels=3, n_actions=4)
        s = m.snapshot()
        self.assertEqual((s["ticks"], s["regime"], s["channels"]), (480, 1, 3))
        self.assertFalse(s["coupled_supported"])
        self.assertEqual(m.observe([0] * 4, 1, [1.0, 2.0, 3.0])["ticks"], 481)

    def test_isolated_bit_exact_continuation(self):
        m = self.trained()
        blob = m.state_bytes()
        code = """
import sys
sys.path.insert(0,sys.argv[1])
from placenta_lifelong_core import LifelongBodyCore
m=LifelongBodyCore.from_state_bytes(sys.stdin.buffer.read())
for i in range(112):
    u=[i%2, 0.5]
    for v in m.predict_next(u,1):
        sys.stdout.buffer.write(v.tobytes())
    snap=m.observe(u,1,[i,i%2,float('nan'),1,-12.])
    sys.stdout.buffer.write(str(sorted(snap.items())).encode())
assert not {'torch','scipy','transformers','core','daemon'} & sys.modules.keys()
sys.stdout.buffer.write(m.state_bytes())
"""
        child = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(MODULE.parent)],
            input=blob,
            capture_output=True,
            check=True,
            timeout=15,
        )
        expected = bytearray()
        for i in range(112):
            u = [i % 2, 0.5]
            for v in m.predict_next(u, 1):
                expected.extend(v.tobytes())
            expected.extend(
                str(sorted(m.observe(u, 1, [i, i % 2, np.nan, 1, -12.0]).items())).encode()
            )
        self.assertEqual(child.stdout, bytes(expected) + m.state_bytes())

    def test_bounded_10000_ticks(self):
        m = self.new(n_channels=256, n_actions=8)
        rng = np.random.default_rng(231)
        y = rng.normal(size=(10000, 256))
        u = rng.uniform(size=(len(y), 8))
        y[:, 0] = np.cumsum(y[:, 0])
        y[::5, 1::7] = np.nan
        begin = time.perf_counter()
        for t in range(len(y)):
            m.observe(u[t], 1.0, y[t])
            if t == 4095:
                size = len(m.state_bytes())
        elapsed = time.perf_counter() - begin
        self.assertLessEqual(len(m.state_bytes()), size * 1.01)
        self.assertLess(elapsed / len(y), 0.002)
        self.assertEqual(m.ticks, len(y))
