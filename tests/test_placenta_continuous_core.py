"""Independent continuous-life referees. Only this test fixture knows the actuators."""

import ast
from copy import deepcopy
import itertools
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

LEAF = Path(__file__).resolve().parents[1] / "core/plastic"
with patch.object(sys, "path", [str(LEAF), *sys.path]):
    import placenta_continuous_core as pc

Mind = pc.PlacentaContinuousMind
BITS = np.array(list(itertools.product((0.0, 1.0), repeat=3)))[[6, 4, 0, 7, 3, 1, 5, 2]]
GAIN = np.array([[13.0, 4.0, 4.0], [4.0, 13.0, 4.0], [4.0, 4.0, 13.0]])
LOADING = np.array([1.0, 0.8, 0.6])


class Plant:
    """No resets. An external driver and delayed self-heating overlap in space."""

    def __init__(self, seed):
        self.rng = np.random.default_rng(seed)
        self.own = np.zeros(3)
        self.out = 0.0
        self.order = [0, 1, 2]

    def step(self, a, dt, load=None):
        # Different control and exogenous dynamics. The mind sees only their sum.
        self.own += -np.expm1(-dt / 0.85) * (GAIN @ BITS[a, self.order] - self.own)
        if load is None:
            decay = math.exp(-dt / 6)
            self.out = decay * self.out + 2 * math.sqrt(1 - decay**2) * self.rng.normal()
        else:
            self.out = load
        return 27 + self.own + self.out * LOADING + self.rng.normal(0, 0.16, 3)


def history(seed=34, length=480):
    plant = Plant(seed)
    rows = []
    for _ in range(length):
        a = int(plant.rng.integers(8))
        dt = plant.rng.uniform(0.42, 0.58)
        rows.append((a, plant.step(a, dt), dt))
    return rows, plant


def fit(rows, actions=8):
    m = Mind(actions, len(rows[0][1]))
    for a, y, dt in rows:
        m.observe(a, y, dt)
    return m, m.consolidate()


class Continuous(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.plant = history()
        cls.m, cls.stats = fit(cls.rows)

    def test_units_clock_sign_and_forecast_before_assimilation(self):
        factor = np.array([-1e-6, 1e6, -2.0])
        shift = np.array([0.01, 10, 2])
        other, s = fit([(a, y * factor + shift, t * 1000) for a, y, t in self.rows])
        self.assertEqual(s["state_dim"], self.stats["state_dim"])
        self.assertAlmostEqual(s["val_log_density"], self.stats["val_log_density"], places=7)
        m = deepcopy(self.m)
        prior = m.digest()
        pred, var = m.predict_horizon([4], [0.4])
        self.assertEqual(prior, m.digest())
        y = np.array([42.0, -10, 30])
        p = m.observe(4, y, 0.4)
        q = other.observe(4, y * factor + shift, 400)
        np.testing.assert_allclose(p["expected_next"], pred[0], atol=1e-12)
        np.testing.assert_allclose(p["pred_var"], var[0], atol=1e-12)
        np.testing.assert_allclose(
            (q["expected_next"] - shift) / factor, p["expected_next"], rtol=1e-7
        )
        for key in ("innovation", "self_effect", "outside_effect"):
            np.testing.assert_allclose(q[key] / factor, p[key], atol=1e-6)
        np.testing.assert_allclose(q["pred_var"] / factor**2, p["pred_var"], rtol=1e-6)
        np.testing.assert_allclose(q["channel_log_density"], p["channel_log_density"], rtol=1e-6)
        self.assertEqual(s["n_challenge_axes"], self.stats["n_challenge_axes"])
        np.testing.assert_allclose(np.array(s["timescales"]) / 1000, self.stats["timescales"])

    def test_views_irregular_gaps_and_first_departure(self):
        rng = np.random.default_rng(77)
        x, rows = 1e6, []
        for t in range(300):
            dt = rng.uniform(0.1, 0.7)
            a = int(rng.integers(2))
            x += dt * (1 + a + rng.normal(0, 0.01))
            rows.append(
                (
                    a,
                    np.array([x, 4 * a + rng.normal(0, 0.05), np.nan if t % 7 else x, 8, np.nan]),
                    dt,
                )
            )
        m, s = fit(rows, 2)
        self.assertEqual(s["active_channels"], 3)
        self.assertIn(0, s["rate_channels"])
        self.assertNotIn(1, s["rate_channels"])
        b = m.observe(0, [np.nan] * 5, 0.5)
        self.assertTrue(np.isnan(b["channel_log_density"]).all())
        p = m.observe(0, [x + 1, 0, np.nan, 123, 15], 0.5)
        self.assertAlmostEqual(p["expected_next"][0] - x, 1, delta=0.08)
        self.assertTrue(np.isnan(p["channel_log_density"][2:]).all())
        self.assertEqual(p["innovation"][3], 115)
        self.assertAlmostEqual(p["log_density"], np.mean(p["channel_log_density"][:2]))
        self.assertTrue(np.isfinite(p["pred_var"]).all())
        self.assertGreater(p["pred_var"][0], 0)
        self.assertEqual(m.record_length(), 302)

    def test_order_selection_and_validation_isolation(self):
        rng = np.random.default_rng(613)
        rows = [(int(rng.integers(3)), rng.normal(size=7), 0.5) for _ in range(400)]
        _, white = fit(rows, 3)
        self.assertEqual(white["state_dim"], 0)
        self.assertGreaterEqual(self.stats["state_dim"], 1)
        with_tail = [(a, np.r_[y, 0.0 if i < 320 else i], dt) for i, (a, y, dt) in enumerate(rows)]
        _, s = fit(with_tail, 3)
        self.assertEqual(s["validation_channels"], 7)
        self.assertEqual(s["active_channels"], 8)
        self.assertAlmostEqual(s["val_log_density"], white["val_log_density"], places=10)

    def test_common_short_lived_shock_competes_on_joint_density(self):
        r = np.random.default_rng(142)
        z, rows = 0.0, []
        for _ in range(400):
            z = 0.2 * z + r.normal()
            rows.append((int(r.integers(4)), r.normal(size=8) * 0.3 + z, 0.5))
        m, s = fit(rows, 4)
        self.assertGreaterEqual(s["state_dim"], 1)
        # Independently check the low-rank update on a masked observation.
        prior = pc._prior(m._state, 1.0, m._tau)
        err = r.normal(size=8)
        err[::2] = np.nan
        (_, root), odds = pc._assimilate(prior, err, m._H, m._noise)
        h = m._H[1::2]
        cov = prior[1] @ prior[1].T
        noise = np.diag(m._noise[1::2])
        joint = noise + h @ cov @ h.T

        def ll(e, M):
            return -(np.linalg.slogdet(M)[1] + e @ np.linalg.solve(M, e)) / 2

        residual = err[1::2]
        self.assertAlmostEqual(odds, ll(residual - h @ prior[0], joint) - ll(residual, noise))
        np.testing.assert_allclose(
            root @ root.T, cov - cov @ h.T @ np.linalg.solve(joint, h @ cov), atol=1e-13
        )

    def test_missing_increments_retain_intervening_actions(self):
        rng = np.random.default_rng(154)
        rows = []
        x = 0.0
        for i in range(349):
            a = int(rng.integers(2))
            x += 1 + 4 * a
            rows.append((a, [x if i % 4 == 0 else np.nan, x], 0.1))
        m, s = fit(rows, 2)
        self.assertEqual(s["rate_channels"], [0, 1])
        m.observe(1, [np.nan, np.nan], 0.1)
        y, var = m.predict_horizon([0, 0], [0.1, 0.1])
        np.testing.assert_allclose(y, [[x + 6] * 2, [x + 7] * 2], atol=1e-8, rtol=0.0)
        p = m.observe(0, [x + 6, x + 6], 0.1)
        np.testing.assert_array_equal(p["expected_next"], y[0])
        np.testing.assert_array_equal(p["pred_var"], var[0])

    def test_integrated_variance_includes_latent_covariance(self):
        # Analytic two-step variance for a stationary, unit-rate integrator.
        m = deepcopy(self.m)
        m._rate[:] = True
        m._state = (np.zeros(m.state_dim), np.eye(m.state_dim))
        dt = m._period
        _, v = m.predict_horizon([0, 1], [dt, dt])
        cross = m._unit**2 * (m._H**2 @ np.exp(-1 / m._tau))
        self.assertTrue((cross > 0).all())
        np.testing.assert_allclose(v[1], 2 * (v[0] + cross), rtol=1e-12)

    def test_multistep_unseen_actions_and_ablations(self):
        m, plant = deepcopy(self.m), deepcopy(self.plant)
        # Best in-sample current-action-only least squares, with an intercept per action.
        static = np.array(
            [np.mean([y for a, y, _ in self.rows if a == j], axis=0) for j in range(8)]
        )
        last = self.rows[-1][1]
        loss = np.zeros(5)
        for _ in range(70):
            actions = plant.rng.integers(8, size=4)
            dts = plant.rng.uniform(0.4, 0.6, 4)
            candidates = [
                m.predict_horizon(actions, dts)[0],
                np.broadcast_to(last, (4, 3)),
                static[actions],
                m.predict_horizon(actions, dts, include_disturbance=False)[0],
                m.predict_horizon(actions, dts, use_actions=False)[0],
            ]
            future = []
            for a, dt in zip(actions, dts, strict=True):
                last = plant.step(a, dt)
                future.append(last)
                m.observe(a, last, dt)
            loss += np.mean((np.stack(candidates) - future) ** 2, axis=(1, 2))
        self.assertTrue((loss[0] < loss[1:]).all(), loss)

    def test_factorial_attribution(self):
        m, plant = deepcopy(self.m), deepcopy(self.plant)
        effects = {}
        for own, other in [(0, 0), (1, 1), (0, 1), (1, 0)]:
            a = int(np.flatnonzero(BITS.sum(1) == own * 3)[0])
            for _ in range(26):
                m.observe(a, plant.step(a, 0.5, load=other * 9.0), 0.5)
            p = m.attribute_window(12, channel_indices=[0, 1])
            self.assertEqual(p["outside_std"].shape, (3,))
            self.assertTrue(np.isfinite(p["outside_log_odds"]))
            self.assertTrue(0 <= p["outside_prob"] <= 1)
            effects[own, other] = p
        for i in (0, 1):
            on, off = effects[i, 1], effects[i, 0]
            self.assertGreater(on["outside_prob"], 0.9)
            self.assertLess(off["outside_prob"], 0.5)
            self.assertGreater((on["outside_delta"] - off["outside_delta"]).mean(), 4.0)
            self.assertGreater(
                (effects[1, i]["self_delta"] - effects[0, i]["self_delta"]).mean(), 12.0
            )

    def test_new_persistent_offset_after_unshared_training(self):
        rng = np.random.default_rng(613)
        rows = [(int(rng.integers(3)), rng.normal(size=7), 0.5) for _ in range(400)]
        m, s = fit(rows, 3)
        self.assertEqual(s["state_dim"], 0)
        for _ in range(12):
            m.observe(0, [8.0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan], 0.5)
        p = m.attribute_window(12, channel_indices=[0])
        self.assertGreater(p["outside_prob"], 0.9)
        self.assertGreater(p["outside_delta"][0], 6.0)
        self.assertLess(m.attribute_window(12, channel_indices=[1])["outside_prob"], 0.5)
        self.assertEqual(m.attribute_window(12, channel_indices=[6])["outside_prob"], 0.5)

    def test_no_certainty_from_a_single_outlier_with_finite_calibration(self):
        m = deepcopy(self.m)
        m.observe(0, [1e6, np.nan, np.nan], 0.5)
        p = m.attribute_window(1)
        # A finite-sample scale mixture has bounded likelihood ratio even
        # far into the tails. Its posterior uncertainty must expand too.
        extreme = deepcopy(self.m)
        extreme.observe(0, [1e12, np.nan, np.nan], 0.5)
        self.assertAlmostEqual(
            p["outside_log_odds"], extreme.attribute_window(1)["outside_log_odds"], places=6
        )
        self.assertGreater(p["outside_std"][0], self.m.attribute_window(1)["outside_std"][0])

    def test_challenge_lag_counts_delivered_contrast_per_tick(self):
        # A large extrapolated steady-state gain that takes ages to emerge
        # should not swamp the response that can actually be elicited now.
        rng = np.random.default_rng(871)
        slow = 0.0
        rows = []
        for a, y, dt in history(length=240)[0]:
            slow += -np.expm1(-dt / 50.0) * (int(a == 0) - 1 / 8 - slow)
            rows.append((a, np.r_[y, slow + rng.normal(0, 0.001)], dt))
        m, s = fit(rows)

        def strength(h):
            contrast = np.einsum("l,lad->ad", -np.expm1(-h / m._poles), m._G)
            return np.sum(contrast**2) / h

        chosen = s["challenge_pulse_ticks"]
        self.assertGreaterEqual(strength(chosen), max(strength(i) for i in range(1, 120)) - 1e-12)

    def test_receding_control_against_four_referees(self):
        targets = [(0, 36.0, 38.0), (1, 36.0, 38.0)]
        actions = list(range(len(BITS)))

        # All controllers get identical unannounced loads, starting state and sensor noise.
        def run(mode):
            m, plant = deepcopy(self.m), deepcopy(self.plant)
            loss = 0.0
            rng = np.random.default_rng(99)
            for t in range(96):
                load = (7.0, 0.0, 6.0, 0.0)[t // 24]
                if mode == "random":
                    a = int(rng.choice(actions))
                elif mode == "passive":
                    a = int(BITS.sum(1).argmin())
                else:
                    a = m.choose_control_action(
                        targets, 96 - t, 0.5, include_disturbance=mode != "blind"
                    )
                    self.assertIn(a, actions)
                actual = plant.step(a, 0.5, load=load)
                loss += sum(max(lo - actual[j], actual[j] - hi, 0.0) ** 2 for j, lo, hi in targets)
                if mode == "open":
                    actual = m.predict_horizon([a], [0.5])[0][0]
                m.observe(a, actual, 0.5)
            return loss

        result = {name: run(name) for name in ("active", "random", "passive", "open", "blind")}
        self.assertEqual(min(result, key=result.get), "active", result)
        start = time.perf_counter()
        for _ in range(40):
            self.m.choose_control_action(targets, 10, 0.5)
        self.assertLess((time.perf_counter() - start) / 40, 0.015)

    def test_bit_exact_resume_during_pending_probe_and_regime_change(self):
        m = deepcopy(self.m)
        n = m.record_length()
        digest = m.record_digest_upto(n)
        rows = m.record_ticks()
        self.assertIsInstance(rows, tuple)
        self.assertEqual(rows[0][0], self.rows[0][0])
        self.assertEqual(rows[0][3], 0)
        rows[-1][2][:] = 0.0
        self.assertEqual(m.record_digest_upto(n), digest)
        ch = m.propose_challenge(np.random.default_rng(100))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stream"
            m.save(path)
            clone = Mind.load(path)
            self.assertEqual(clone.digest(), m.digest())
            with patch.object(pc.os, "replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    m.save(path)
            self.assertEqual([path], list(path.parent.iterdir()))
            code = """import sys
sys.path.insert(0,sys.argv[1])
from placenta_continuous_core import PlacentaContinuousMind
m=PlacentaContinuousMind.load(sys.argv[2])
print(m.digest())
p=m.observe(int(sys.argv[3]),[30.,32.,31.],.5)
print(m.digest(),p['expected_next'].tobytes().hex())
assert not {'torch','transformers','core','daemon'} & set(sys.modules)
"""
            out = subprocess.check_output(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    code,
                    str(LEAF),
                    str(path),
                    str(ch["actions"][0]),
                ],
                text=True,
            ).splitlines()
            self.assertEqual(out[0], m.digest())
            p = m.observe(ch["actions"][0], [30.0, 32.0, 31.0], 0.5)
            self.assertEqual(out[1], m.digest() + " " + p["expected_next"].tobytes().hex())
        self.assertEqual(m.begin_new_regime(), 1)
        self.assertEqual(m.record_digest_upto(n), digest)
        self.assertEqual(m.law_alarm_state()["challenges_seen"], 0)
        self.assertEqual(m.record_length(), n + 1)
        self.assertEqual(m.observe(0, [30.0, 31.0, 32.0], 0.5)["expected_next"].shape, (3,))
        self.assertEqual(m.record_ticks()[-1][-1], 1)


class RobustFit(unittest.TestCase):
    def test_late_walk_forecasts_match_persistence_and_beat_static_rates(self):
        for seed, width in ((303, 12), (1072, 240)):
            with self.subTest(seed=seed):
                self._check_late_walk(seed, width)

    def _check_late_walk(self, seed, width):
        # Forty disjoint future windows, starting 800 ticks after the fit.
        # The two rivals use only the last observation or the fitted mean
        # increment per action. Normalize by the lived h-step change power.
        rng = np.random.default_rng(seed)
        stop, first, h = 240, 1040, 8
        actions = rng.integers(8, size=first + 40 * h)
        start = rng.uniform(1e6, 9e6, width)
        increments = rng.normal(0, 2000 * math.sqrt(0.5), (len(actions), len(start)))
        levels = np.rint(start + increments.cumsum(0))
        m, _ = fit([(actions[i], levels[i], 0.5) for i in range(stop)])
        scale = np.mean((levels[h:stop] - levels[: stop - h]) ** 2, axis=0)
        change = np.diff(levels[:stop], axis=0)
        static = np.stack([change[actions[1:stop] == k].mean(0) for k in range(8)])
        losses = []
        for i in range(stop, len(actions)):
            if i >= first and (i - first) % h == 0:
                future = actions[i : i + h]
                prediction = m.predict_horizon(future, [0.5] * h)[0][-1]
                last = levels[i - 1]
                rivals = np.stack([prediction, last, last + static[future].sum(0)])
                losses.append((rivals - levels[i + h - 1]) ** 2 / scale)
            m.observe(actions[i], levels[i], 0.5)
        ours, persistence, linear = np.mean(losses, axis=(0, 2))
        # An unbiased walk's conditional mean IS persistence. Allow one
        # sampling error of its squared Gaussian increments, not a lucky win.
        self.assertLessEqual(ours, persistence * (1 + math.sqrt(2 / (len(losses) * len(start)))))
        self.assertLess(ours, linear)

    def test_shared_reverting_motion_competes_with_local_walks(self):
        # The same slow, temporary offset drives all three readouts.
        m, _ = fit(history(6)[0])
        self.assertGreater(m.state_dim, 0)
        self.assertTrue((m._local_decay > 0).all())

    def test_tail_gust_does_not_turn_bounded_response_into_a_walk(self):
        # A bounded, quantized response and a genuine walk share one life.
        # Put the only external pulse entirely inside the validation tail.
        rng = np.random.default_rng(709)
        heat = ambient = walk = 0.0
        rows = []
        for i, a in enumerate(np.repeat(rng.integers(2, size=60), 4)):
            ambient = 0.9 * ambient + rng.normal(scale=0.5)
            gust = (18 - 11 * a) if 202 <= i < 213 else 0
            heat += -np.expm1(-0.5 / 1.2) * (20 * a + gust - heat)
            walk += rng.normal()
            rows.append((a, [round(heat + ambient), walk], 0.5))
        m, stats = fit(rows, 2)
        self.assertGreater(m._local_decay[0], 0)
        self.assertEqual(stats["rate_channels"], [1])
        self.assertEqual(m._local_decay[1], 0)
        # A large displacement should wash out only on the bounded channel.
        m.observe(0, [40.0, walk + 100], 0.5)
        mean, _ = m.predict_horizon([0], [sum(dt for _, _, dt in rows)])
        self.assertLess(mean[0, 0], 20)
        self.assertAlmostEqual(mean[0, 1], walk + 100)

    def test_diffusing_level_keeps_offset_and_grows_variance_through_gaps(self):
        m = self._wandering_baseline()
        gaps = [0.25, 0.75, 1.0, 5.0]
        mean, var = m.predict_horizon([1] * len(gaps), gaps)
        np.testing.assert_allclose(mean, mean[0, 0], atol=1e-6)
        slope = np.diff(var[:, 0]) / gaps[1:]
        self.assertGreater(slope[0], 0.0)
        np.testing.assert_allclose(slope, slope[0], rtol=1e-11)
        self.assertAlmostEqual(mean[0, 0] - m.predict_horizon([0], [0.25])[0][0, 0], 100, delta=1)
        for i, dt in enumerate(gaps):
            step = m.observe(1, [np.nan], dt)
            np.testing.assert_allclose(step["expected_next"], mean[i])
            np.testing.assert_allclose(step["pred_var"], var[i])

    def _wandering_baseline(self):
        # The action sets an instantaneous level. Its residual wanders.
        # Treating the entire measurement as a rate loses the action contrast.
        rng = np.random.default_rng(814)
        actions = rng.integers(2, size=360)
        levels = 100 * actions + rng.normal(size=len(actions)).cumsum()
        m, stats = fit([(a, [v], 0.5) for a, v in zip(actions, levels, strict=True)], 2)
        self.assertEqual(stats["rate_channels"], [])
        self.assertEqual(m._local_decay[0], 0.0)
        return m

    def test_distant_but_settled_level_is_not_a_fresh_outside_force(self):
        m = self._wandering_baseline()
        for _ in range(15):
            step = m.observe(1, [250.0], 0.5)
        self.assertLess(m.attribute_window(6)["outside_prob"], 0.5)
        self.assertAlmostEqual(step["outside_score"], 0.0)
        m.observe(1, [np.nan], 1.5)
        m.observe(1, [254.0], 0.5)
        # Same sqrt(elapsed) coordinates as the calibration residuals.
        self.assertAlmostEqual(m._windows[-1][1, 0] * m._unit[0], 4 / math.sqrt(4))

    def test_zero_drift_rate_scales_with_elapsed_time_not_its_square(self):
        rng = np.random.default_rng(270)
        dt = rng.uniform(0.2, 1.3, size=320)
        walk = (rng.normal(size=len(dt)) * np.sqrt(dt)).cumsum()
        rows = [
            (0, [v if i % 7 else np.nan], t) for i, (v, t) in enumerate(zip(walk, dt, strict=True))
        ]
        m, stats = fit(rows, 1)
        self.assertEqual(stats["rate_channels"], [0])
        m.observe(0, [np.nan], 3.0)
        gaps = [0.5, 2.0, 0.25]
        mean, var = m.predict_horizon([0] * len(gaps), gaps)
        np.testing.assert_allclose(mean, walk[-1], atol=1e-12)
        elapsed = 3.0 + np.cumsum(gaps)
        q = var[:, 0] / elapsed
        np.testing.assert_allclose(q, q[0], rtol=1e-12)
        self.assertGreater(q[0], 0)
        np.testing.assert_allclose(m.observe(0, [np.nan], gaps[0])["pred_var"], var[0])

    def test_unconfirmed_deviation_is_not_certain_external_motion(self):
        rng = np.random.default_rng(17)
        m, stats = fit([(0, rng.normal(size=1), 0.5) for _ in range(160)], 1)
        self.assertEqual(stats["state_dim"], 0)
        m.observe(0, [0.0], 0.5)
        p = m.observe(0, [1.0], 0.5)
        self.assertGreater(p["outside_std"][0], 0.0)
        self.assertLess(abs(p["outside_effect"][0]), abs(p["innovation"][0]))

    def test_short_irregular_tick_keeps_decay_finite(self):
        rows = [
            (a, np.r_[y, 0.0], 0.001 if i == 1 else dt)
            for i, (a, y, dt) in enumerate(history(length=140)[0])
        ]
        m, _ = fit(rows)
        self.assertTrue(np.isfinite(m.predict_horizon([0], [0.5])[0]).all())

    def test_persistent_excess_after_quiet_fit_follows_channel_through_actions(self):
        rng = np.random.default_rng(26)
        rows = [
            (a, GAIN @ BITS[a] + rng.normal(0, 0.25, 3), 0.5)
            for a in np.repeat(rng.integers(8, size=64), 4)
        ]
        m, _ = fit(rows)
        for _ in range(4):
            m.observe(2, [10.0, 0.0, 0.0], 0.5)
        expected = GAIN @ BITS[3] + [10.0, 0.0, 0.0]
        predicted = m.predict_horizon([3, 3], [0.5, 0.5])[0]
        np.testing.assert_allclose(predicted, np.tile(expected, (2, 1)), atol=1.0)
        blind = m.predict_horizon([3], [0.5], include_disturbance=False)[0][0]
        np.testing.assert_allclose(blind, GAIN @ BITS[3], atol=1.0)

    def test_irregular_accumulators_with_correlated_rate_noise(self):
        rng = np.random.default_rng(217)
        rows = []
        q = np.zeros(32)
        y = np.zeros_like(q)
        for i in range(258):
            dt = 0.5 + (20 if i % 86 == 0 else 0)
            q = 0.97 * q + rng.normal(0, 0.25, q.size)
            y += dt * (10 + 8 * abs(q))
            rows.append((int(rng.integers(8)), np.floor(y), dt))
        _, stats = fit(rows)
        self.assertEqual(stats["rate_channels"], list(range(len(y))))

    def test_abrupt_outside_loads_and_leftover_inertia(self):
        # Irregular exploration, then short loads with less than a full
        # cooldown. Staying above baseline alone does not imply a new load.
        hits = np.zeros((2, 2), int)
        for seed in range(10):
            hits += self._cell_counts(seed)
        self.assertGreaterEqual(hits.min(), 85, hits)

    @staticmethod
    def _cell_counts(seed):
        rng = np.random.default_rng(seed)
        x = np.zeros(3)
        soak = 0.0
        z = 0.0
        y = 0.0
        j = 0

        def run(a, push):
            nonlocal x, soak, z, y, j
            own = BITS[a]
            z = 0.95 * z + rng.normal(0, 0.18)
            soak += 0.016 * ((own + push).sum() - soak)
            x += 0.34 * (
                16 * own + 4 * own.sum() + 14 * push + 4 * push.sum() - 11 * push * own - x
            )
            if j % 2 == 0:
                y = np.rint(x + soak + z + rng.normal(0, 0.3, x.shape))
            j += 1
            return y

        actions = np.repeat(rng.integers(8, size=75), rng.choice([1, 3, 9], size=75))[:250]
        m, _ = fit([(a, run(a, np.zeros(3)), 0.5) for a in actions])
        hits = np.zeros((2, 2), int)
        live = np.flatnonzero(BITS.sum(1) > 0)
        for i in rng.permutation(40):
            acting, outside = i // 20, (i // 10) % 2
            a = int(rng.choice(live)) if acting else 2
            load = BITS[rng.choice(live)] * outside
            for _ in range(6):
                m.observe(a, run(a, load), 0.5)
            estimate = m.attribute_window(6)
            hits[acting, outside] += (estimate["outside_prob"] > 0.5) == bool(outside)
            for _ in range(3):
                m.observe(2, run(2, np.zeros(3)), 0.5)
        return hits

    def test_local_residual_survives_missing_arrivals_and_decays(self):
        # Independent persistent offsets. No common driver can predict all of them.
        rng = np.random.default_rng(214)
        rows = []
        x = np.zeros(16)
        for a in rng.integers(2, size=350):
            x = 0.86 * x + rng.normal(size=x.size)
            rows.append((a, 20 * a + x, 0.5))
        m, stats = fit(rows, 2)
        self.assertFalse(stats["rate_channels"])
        base = m.predict_horizon([0], [0.5])[0][0]
        surprise = np.linspace(-6, 6, len(x))
        reference = deepcopy(m)
        reference.observe(0, base, 0.5)
        m.observe(0, base + surprise, 0.5)
        pred, var = m.predict_horizon([1, 1, 1], [0.5, 0.5, 40.0])
        blind = m.predict_horizon([1, 1, 1], [0.5, 0.5, 40.0], include_disturbance=False)[0]
        matched = reference.predict_horizon([1], [0.5])[0][0]
        self.assertLess(np.std(pred[0] - matched - surprise), np.std(surprise) / 2)
        np.testing.assert_array_equal(
            blind[0], reference.predict_horizon([1], [0.5], include_disturbance=False)[0][0]
        )
        self.assertLess(np.linalg.norm(pred[-1] - blind[-1]), np.linalg.norm(pred[0] - blind[0]))
        m.observe(1, np.full_like(x, np.nan), 0.5)
        p = m.observe(1, np.full_like(x, np.nan), 0.5)
        np.testing.assert_allclose(p["expected_next"], pred[1])
        np.testing.assert_allclose(p["pred_var"], var[1])

    def test_noisy_last_fold_does_not_turn_levels_into_integrators(self):
        for seed in range(6):
            with self.subTest(seed=seed):
                rng = np.random.default_rng(seed)
                rows, x, d, total = [], np.zeros(3), 0.0, 0.0
                for i, a in enumerate(np.repeat(rng.integers(8, size=64), 4)):
                    x += 0.3 * (GAIN @ BITS[a] - x)
                    d = 0.97 * d + rng.normal(0, 0.4)
                    if i % 2 == 0:
                        y = np.rint(x + d + rng.normal(size=3) * 0.3)
                    total += 1 + BITS[a, 1] + rng.random()
                    rows.append((a, np.r_[y, total], 0.5))
                _, stats = fit(rows)
                self.assertEqual(stats["rate_channels"], [3])
                self.assertGreaterEqual(stats["challenge_pulse_ticks"], 2)

    def test_unseen_action_has_zero_leverage_on_sparse_irregular_record(self):
        rng = np.random.default_rng(9026)
        actions = np.repeat(rng.choice([0, 1, 2, 3, 4, 5, 7], size=86), 3)
        dt = rng.uniform(0.5, 0.511, len(actions))
        dt[::86] += 20
        y = rng.normal(size=(len(actions), 15)).cumsum(0)
        y[rng.random(size=y.shape) < 0.84] = np.nan
        m, _ = fit(list(zip(actions, y, dt, strict=True)))
        future, variance = m.predict_horizon([6] * 8, [0.5] * 8)
        self.assertTrue(np.isfinite(variance).all() and np.isfinite(future).all())
        self.assertLess(np.abs(future).max(), 2 * np.nanmax(abs(y)))
        np.testing.assert_array_equal(
            future, m.predict_horizon([6] * 8, [0.5] * 8, use_actions=False)[0]
        )
        self.assertTrue(all(6 not in c["pair"] for c in m._accounts))

    def test_long_response_does_not_license_an_unlived_pulse(self):
        rng = np.random.default_rng(9026)
        rows, x = [], 0.0
        actions = np.repeat(rng.choice([0, 1, 2, 3, 4, 5, 7], size=86), 3)
        for i, a in enumerate(actions):
            x += -np.expm1(-0.5 / 65) * (a - x)
            rows.append((a, [x + rng.normal(0, 0.0005), x if i % 4 == 0 else np.nan], 0.5))
        _, stats = fit(rows)
        longest = max(len(list(group)) for _, group in itertools.groupby(actions))
        self.assertLessEqual(stats["challenge_pulse_ticks"], longest)

    def test_factorial_attribution_across_lives_and_exact_record(self):
        hits = np.zeros((2, 2), int)
        for seed in range(10):
            rows, plant = history(seed)
            m, _ = fit(rows)
            for own, other in itertools.product(range(2), repeat=2):
                a = int(np.flatnonzero(BITS.sum(1) == 3 * own)[0])
                for _ in range(16):
                    m.observe(a, plant.step(a, 0.5, load=other * 9), 0.5)
                estimate = m.attribute_window(10)
                hits[own, other] += (estimate["outside_prob"] > 0.5) == other
            for action, dt, values, regime in m.record_ticks():
                self.assertEqual(
                    (type(action), type(dt), type(values), type(regime)),
                    (int, float, np.ndarray, int),
                )
        self.assertGreaterEqual(hits.min(), 9, hits)


def cached_body(seed, tail=True, earlier=()):
    """Two samples per read. External disturbances are absent from the action alphabet."""
    rng = np.random.default_rng(seed)
    x = np.zeros(3)
    shared = 0.0
    held = np.zeros(12)
    counter = 0.0
    walk = 0.0
    tick = 0

    def read(a, push):
        nonlocal x, shared, held, tick, counter, walk
        own = BITS[a]
        shared = 0.94 * shared + rng.normal(0, 0.2)
        x += 0.34 * (16 * own + 4 * own.sum() + 14 * push + 4 * push.sum() - 11 * push * own - x)
        if tick % 2 == 0:
            held = np.rint(np.repeat(x + shared, 4) + rng.normal(0, 0.3, 12))
        tick += 1
        counter += 40 * own[2] + rng.random()
        walk += rng.normal()
        return np.r_[held, counter, walk, rng.normal(size=8)]

    rows = []
    deck = np.r_[rng.permutation(8), rng.integers(8, size=54)]
    actions = np.repeat(deck, np.r_[np.full(8, 9), rng.choice([1, 3, 9], size=54)])[:240]
    for i, a in enumerate(actions):
        push = np.ones(3) if tail and 202 <= i < 213 else np.zeros(3)
        for start, outside in earlier:
            if start <= i < start + 11:
                push = BITS[outside]
        rows.append((a, read(a, push), 0.5))
    return rows, read


class CachedFeedback(unittest.TestCase):
    def test_cache_lag_does_not_rewrite_local_dynamics(self):
        rows, read = cached_body(1, tail=False)
        m, _ = fit(rows)
        decay = m._local_decay.copy()
        for tick, a in enumerate((2, 2, 2, 2, 3, 3, 2, 2)):
            y = read(a, np.zeros(3))
            prior = m._local * np.exp(-decay)
            variance = m._local_var * np.exp(-2 * decay) - m._local_power * np.expm1(-2 * decay)
            p = m.observe(a, y, 0.5)
            np.testing.assert_array_equal(m._local_decay, decay)
            # Check the conditional scalar update after removing any shared mode.
            raw = (y - m._origin - p["self_effect"]) / m._unit - m._bias
            error = raw - m._H @ m._state[0] - prior
            gain = variance / (variance + m._measurement)
            self.assertTrue(np.all(gain[:12] < 1))
            self.assertGreater(gain[:12].min(), 0)
            expected = prior if tick % 2 else prior + gain * error
            np.testing.assert_allclose(m._local[:12], expected[:12], atol=1e-13)

    def test_cached_repeat_is_not_fresh_evidence_of_an_offset(self):
        rows, read = cached_body(3, tail=False)
        m, _ = fit(rows)
        # First observation after fitting is a refresh. Turn on during
        # the duplicate tick and compare with withholding that stale row.
        m.observe(2, read(2, np.zeros(3)), 0.5)
        blank = deepcopy(m)
        y = read(3, np.zeros(3))
        np.testing.assert_array_equal(y[:12], m._last[:12])
        m.observe(3, y, 0.5)
        y[:12] = np.nan
        blank.observe(3, y, 0.5)
        np.testing.assert_allclose(m._local[:12], blank._local[:12], atol=1e-13)

    def test_observed_short_memory_is_not_assigned_the_full_fit_span(self):
        rows, _ = cached_body(1, tail=False)
        m, _ = fit(rows)
        # At fixed parameters a cached response cannot freeze the local offset
        # for the entire calibration record. Compare with the held-out length.
        self.assertLess(np.median(1 / m._local_decay[:12]), len(rows) / 5)

    def test_calm_control_with_sample_and_hold(self):
        # Identical two-tick cache and disturbances for both controllers.
        # Compare the miss in raw units against half a quantization step.
        miss = [[], []]
        for seed in range(4):
            original, _ = fit(cached_body(seed, tail=False)[0])
            for mode in (0, 1):
                _, read = cached_body(seed, tail=False)
                m = deepcopy(original)
                for v in range(12):
                    i = 4 * (v % 3)
                    lo = (9, 11, 13, 15)[v // 3]
                    for _ in range(2):
                        m.observe(2, read(2, np.zeros(3)), 0.5)
                    for step in range(8):
                        a = m.choose_control_action(
                            [(i, lo, lo + 6)], 8 - step, 0.5, include_disturbance=bool(mode)
                        )
                        y = read(a, np.zeros(3))
                        if step >= 3:
                            miss[mode].append(max(0, lo - y[i], y[i] - lo - 6))
                        m.observe(a, y, 0.5)
        self.assertLess(np.mean(miss[1]), 0.5)
        self.assertLessEqual(np.sum(miss[1]), np.sum(miss[0]) + len(miss[0]) / 6)

    def test_background_burst_preserves_spatial_directions(self):
        ranks = []
        for seed in range(20):
            rows, _ = cached_body(seed)
            m, stats = fit(rows)
            ranks.append(stats["n_challenge_axes"])
            if ranks[-1] == 3:
                contrast = np.stack([BITS[k["pair"][0]] - BITS[k["pair"][1]] for k in m._accounts])
                self.assertEqual(np.linalg.matrix_rank(contrast), 3)
        self.assertGreaterEqual(ranks.count(3), 19, ranks)

    def test_independent_nonflat_noise_has_no_challenge(self):
        for seed in range(4):
            rng = np.random.default_rng(seed)
            rows, _ = cached_body(seed)
            noisy = [(a, rng.normal(size=24), dt) for a, _, dt in rows]
            m, s = fit(noisy)
            self.assertEqual(s["n_challenge_axes"], 0)
            self.assertFalse(m.propose_challenge(rng)["valid"])

    def test_missing_refresh_in_validation_does_not_poison_full_refit(self):
        rows, _ = cached_body(1, tail=False)
        rows[220][1][0] = np.nan
        rows[222][1][1] = np.nan
        m, _ = fit(rows)
        mean, var = m.predict_horizon([2, 3], [0.5, 0.5])
        self.assertTrue(np.isfinite(mean).all())
        self.assertTrue(np.isfinite(var).all())
        self.assertTrue(np.isnan(m.record_ticks()[220][2][0]))

    def test_equal_value_after_missed_refresh_is_an_arrival(self):
        rows, _ = cached_body(1, tail=False)
        m, _ = fit(rows)
        previous = m.record_ticks()[-1][2]
        m.observe(2, np.full_like(previous, np.nan), 0.5)
        m.observe(2, previous, 0.5)
        self.assertTrue(np.isfinite(m._windows[-1][1, :12]).all())

    def test_periodic_counter_is_not_overridden_by_refresh_contrasts(self):
        rng = np.random.default_rng(0)
        actions = np.repeat(rng.integers(8, size=60), 4)
        counts = np.cumsum(1 + 40 * BITS[actions], axis=0)
        rows = [(a, counts[i - i % 2], 0.5) for i, a in enumerate(actions)]
        _, s = fit(rows)
        self.assertEqual(s["rate_channels"], [0, 1, 2])

    def test_background_inside_early_folds_cannot_erase_driven_coordinates(self):
        earlier = ((18, 5), (67, 3), (121, 1), (161, 7))
        for seed in (2, 3):
            with self.subTest(seed=seed):
                rows, _ = cached_body(seed, earlier=earlier)
                m, _ = fit(rows)
                # Test actual predicted intervention differences, not only an SVD count.
                means = np.stack(
                    [
                        m.predict_horizon([a] * 6, [0.5] * 6, include_disturbance=False)[0][-1, :12]
                        for a in range(8)
                    ]
                )
                paired = np.stack(
                    [
                        means[BITS[:, i] == 1].mean(0) - means[BITS[:, i] == 0].mean(0)
                        for i in range(3)
                    ]
                )
                self.assertTrue(np.all(paired.max(0) > 0))
                np.testing.assert_array_equal(paired.argmax(0), np.repeat(np.arange(3), 4))

    def test_tail_burst_cannot_hide_new_simultaneous_offsets(self):
        hits = np.zeros((2, 2, 2), int)
        for seed in range(4):
            rows, read = cached_body(seed)
            m, _ = fit(rows)
            for i in np.random.default_rng(seed).permutation(40):
                acting, outside = i // 20, (i // 10) % 2
                a = 3 if acting else 2
                for _ in range(8):
                    m.observe(2, read(2, np.zeros(3)), 0.5)
                for _ in range(6):
                    m.observe(a, read(a, np.ones(3) * outside), 0.5)
                for j, channels in enumerate((None, range(12))):
                    p = m.attribute_window(6, channel_indices=channels)["outside_prob"]
                    hits[j, acting, outside] += int((p > 0.5) == outside)
        self.assertGreaterEqual(hits.min(), 34, hits)


class Betting(unittest.TestCase):
    def test_weak_uncertified_direction_cannot_starve_certified_axes(self):
        visits = np.full(3, 12)
        wealth = np.array([[350.0, 0.1], [350.0, 0.1], [1.0, 1.0]])
        for _ in range(16):
            k = int(pc._next_axes(visits, wealth, 300.0, np.zeros_like(wealth)))
            visits[k] += 1
        self.assertTrue(np.all(visits > 12), visits)
        self.assertEqual(np.argmax(visits), 2)

    def test_short_uneven_exposure_does_not_invent_or_lose_a_direction(self):
        # Widely different holds and incomplete coverage at early fold
        # boundaries. Extra weak modes steal the tests needed for a reversal.
        for seed in (5, 6, 11):
            with self.subTest(seed=seed):
                rng = np.random.default_rng(seed)
                x = np.zeros(3)
                ambient = 0.0
                rows = []
                actions = np.repeat(rng.integers(8, size=75), rng.choice([1, 3, 9], size=75))[:250]
                for i, a in enumerate(actions):
                    load = BITS[a]
                    x += 0.33 * (16 * load + 4 * load.sum() - x)
                    ambient = 0.94 * ambient + rng.normal(0, 0.35)
                    if i % 2 == 0:
                        y = np.rint(np.repeat(x + ambient, 4) + rng.normal(0, 0.3, 12))
                    rows.append((a, np.r_[y, ambient + rng.normal(0, 0.3, 6)], 0.5))
                _, stats = fit(rows)
                self.assertEqual(stats["n_challenge_axes"], 3)
                if seed == 5:
                    repeated = [(a, np.repeat(y, 4), t) for a, y, t in rows]
                    _, replicated = fit(repeated)
                    self.assertEqual(replicated["n_challenge_axes"], 3)
                if seed == 6:
                    # Many independent views of just the common response
                    # must not silence contrasts on the original coordinates.
                    wider = [
                        (a, np.r_[y, BITS[a].sum() + rng.normal(0, 0.25, 24)], dt)
                        for a, y, dt in rows
                    ]
                    _, expanded = fit(wider)
                    self.assertEqual(expanded["n_challenge_axes"], 3)

    def test_common_component_does_not_hide_precise_differential_axes(self):
        rng = np.random.default_rng(42)
        rows = []
        for a in rng.integers(8, size=480):
            shared = 20 * BITS[a].sum()
            rows.append((a, shared + BITS[a] + rng.normal(0, 0.45, 3), 0.5))
        m, s = fit(rows)
        self.assertEqual(s["n_challenge_axes"], 3)
        self.assertTrue(
            any(
                BITS[p].sum() == BITS[q].sum() or np.ptp(BITS[p] - BITS[q]) > 0
                for p, q in (c["pair"] for c in m._accounts)
            )
        )

    def test_adaptive_axis_uses_only_the_past_and_explores(self):
        m, _ = fit(history()[0])
        rng = np.random.default_rng(15)
        r = len(m._accounts)
        order = []
        for i in range(66):
            ch = m.propose_challenge(rng)
            k = ch["axis"]
            order.append(k)
            _, offset, projection, _ = m._pending
            direction = -1 if i >= 36 and k == 1 else 1
            y = offset + projection * (ch["baseline"] + direction * ch["sign"]) / (
                projection @ projection
            )
            found = m.score_challenge(ch, y)
            if i == 35:
                self.assertEqual(found["certified_axes"], r)
            if found["alarm"]:
                break
        self.assertEqual(set(order[36:]), set(range(r)))
        self.assertGreater(order[36:].count(1), len(order[36:]) / 2, order)

    def test_ten_thousand_adaptive_cauchy_lives(self):
        # A fresh fair sign is drawn AFTER the predictable arm decision.
        # Group by local visit number so the actual polynomial has the right degree.
        rng = np.random.default_rng(9530)
        lives, r, alpha, horizon = 10000, 3, 0.01, 90
        visits = np.zeros((lives, r), dtype=int)
        wealth = np.ones((lives, r, 2))
        recent = np.zeros_like(wealth)
        coeff = np.zeros((lives, r, 2, horizon + 1))
        rows = np.arange(lives)
        threshold = r / alpha
        focused = np.zeros(lives, bool)
        for t in range(horizon):
            arms = pc._next_axes(visits, wealth, threshold, recent)
            focused |= (wealth.max(-1) >= threshold).all(-1)
            sign = rng.choice([-1.0, 1.0], size=lives)
            drift = rng.standard_cauchy(lives) * 100 + (t - 45) * 10
            # Establish one direction for half the lives before the shocks.
            gain = np.where((rows % 2 == 0) & (t < 36), 1e6, 0.0)
            x = sign * drift + gain
            q = x / np.hypot(x, 1.0)
            recent[rows, arms] = np.stack([q, -q], -1)
            degree = visits[rows, arms] + 1
            for n in np.unique(degree):
                b = rows[degree == n]
                k = arms[b]
                old = wealth[b, k]
                c, e = pc._bet(coeff[b, k, :, :n], np.stack([q[b], -q[b]], -1))
                wealth[b, k] = np.where(old >= threshold, old, e)
                coeff[b, k, :, : n + 1] = c
            visits[rows, arms] += 1
        alarm = (wealth.min(-1) >= threshold).any(-1)
        false_side = (wealth[:, :, 1] >= threshold).any(-1)
        self.assertGreater(focused.sum(), lives // 3)
        self.assertLessEqual(alarm.mean(), alpha)
        self.assertLessEqual(false_side.mean(), alpha)

    def test_symmetric_contrast_orientation_survives_units(self):
        pulses = []
        for scale in (1.0, -4.7):
            r = np.random.default_rng(2)
            rows = [(a, [scale * (a + r.normal(0, 0.1)) + 7], 0.5) for a in r.integers(2, size=120)]
            m, _ = fit(rows, 2)
            pulses.append(m.propose_challenge(r)["actions"])
        self.assertEqual(*pulses)

    def test_exact_mixture_and_optional_stopping(self):
        # Enumerate all fresh assignments, compare every prefix with a separate
        # power-polynomial integral, and stop adaptively on each path.
        baseline = [100.0, -50.0, 0.1, 2.0, -400.0, 0.0, 90.0]
        capital = []
        for signs in itertools.product((-1, 1), repeat=len(baseline)):
            coeff = np.zeros(1)
            bets = []
            for n, (sign, shift) in enumerate(zip(signs, baseline, strict=True), 1):
                x = sign * shift + 0.2
                q = -x / math.hypot(x, 1.0)
                bets.append(q)
                coeff, e = pc._bet(coeff, q)
                exact = 1 / (n + 1)
                for start in range(1, n + 1):
                    poly = np.array([1.0])
                    for b in bets[start - 1 :]:
                        poly = np.convolve(poly, [1.0, b])
                    exact += sum(v / (j + 1) for j, v in enumerate(poly)) / (start * (start + 1))
                self.assertAlmostEqual(float(e), exact, delta=1e-13)
                if e >= 2:
                    break
            capital.append(e)
        self.assertLessEqual(np.mean(capital), 1 + 1e-14)

    def test_challenge_cannot_certify_a_different_intervention(self):
        m, _ = fit(history()[0])
        rng = np.random.default_rng(11)
        ch = m.propose_challenge(rng)
        for a in ch["actions"]:
            m.observe((a + 1) % m.n_actions, np.ones(3), 0.5)
        with self.assertRaises(ValueError):
            m.score_challenge(ch, np.ones(3))
        self.assertEqual(m.law_alarm_state()["challenges_seen"], 0)

    def test_thousand_null_lives_with_jumps_ramps_and_nonnegative_gain(self):
        # Same update as the live accounts, batched over independent lives.
        rng = np.random.default_rng(552)
        lives, r, alpha = 1200, 3, 0.01
        coeff = np.zeros((lives, r, 2, 1))
        crossed = np.zeros((lives, r, 2), bool)
        for t in range(180):
            u = rng.choice([-1.0, 1.0], size=(lives, r))
            drift = (t - 90) * 50 + rng.choice([-1e5, 0.0, 1e5], size=(lives, 1))
            x = u * (drift + rng.normal(size=u.shape)) + np.array([1.0, 0.0, -1.0])
            score = x / np.hypot(x, 1.0)
            coeff, e = pc._bet(coeff, np.stack([score, -score], axis=-1))
            crossed |= e >= r / alpha
        false = crossed.all(-1).any(-1).mean()
        self.assertLessEqual(false, alpha)
        self.assertTrue(crossed.any())

    def test_randomized_complementary_pulses_and_both_permutations(self):
        for perm in ([1, 2, 0], [1, 0, 2]):
            rows, plant = history()
            m, s = fit(rows)
            r = s["n_challenge_axes"]
            self.assertEqual(r, 3)
            rng = np.random.default_rng(83)

            def trial(m=m, s=s, rng=rng, plant=plant):
                ch = m.propose_challenge(rng)
                self.assertEqual(len(ch["actions"]), s["challenge_pulse_ticks"])
                for a in ch["actions"]:
                    y = plant.step(a, 0.5, load=0.0)
                    m.observe(a, y, 0.5)
                return m.score_challenge(ch, y)

            for i in range(45 * r):
                info = trial()
                if i < r:
                    self.assertEqual(info["axis"], i)
                self.assertEqual(info["threshold"], r / m.alpha)
                self.assertFalse(info["alarm"])
            self.assertGreaterEqual(m.law_alarm_state()["certified_axes"], 1)
            self.assertEqual(m.law_alarm_state()["reversed_axes"], 0)
            plant.order = perm
            for after in range(1, 90 * r + 1):
                if trial()["alarm"]:
                    break
            self.assertTrue(m.law_alarm_state()["alarm"], perm)
            if perm == [1, 2, 0]:
                self.assertLessEqual(after, 40)
            self.assertGreaterEqual(m.law_alarm_state()["reversed_axes"], 1)
            self.assertTrue(trial()["alarm"])

    def test_no_double_scoring_no_peeking_and_conservative_missingness(self):
        rows, _ = history()
        m, _ = fit(rows)
        twin = deepcopy(m)
        ch = m.propose_challenge(np.random.default_rng(234))
        other = twin.propose_challenge(np.random.default_rng(74))
        self.assertEqual(ch["baseline"], other["baseline"])
        with self.assertRaises(ValueError):
            m.propose_challenge(np.random.default_rng(2))
        with self.assertRaises(ValueError):
            m.score_challenge({**ch, "sign": -ch["sign"]}, np.ones(3))
        q = m.score_challenge(ch, np.full(3, np.nan))
        self.assertAlmostEqual(q["e_pos"], 0.75)
        self.assertAlmostEqual(q["e_neg"], 0.75)
        with self.assertRaises(ValueError):
            m.score_challenge(ch, np.ones(3))


class Guard(unittest.TestCase):
    def test_input_contract_and_empty_model(self):
        m = Mind(2, 3)
        for row in [
            (-1, [0] * 3, 1.0),
            (True, [0] * 3, 1.0),
            (2, [0] * 3, 1.0),
            (0, [0] * 3, 0.0),
            (0, [0] * 3, float("nan")),
            (0, [0] * 2, 0.5),
            (0, [np.inf] * 3, 1.0),
        ]:
            with self.assertRaises((ValueError, TypeError)):
                m.observe(*row)
        self.assertEqual(m.record_length(), 0)
        for i in range(20):
            m.observe(i % 2, [np.nan, 0, 2], 0.5)
        stats = m.consolidate()
        self.assertEqual(stats["active_channels"], 0)
        self.assertEqual(stats["n_challenge_axes"], 0)
        self.assertEqual(stats["state_dim"], 0)
        self.assertIn(m.choose_control_action([(2, 1, 3)], 2, 0.5), range(2))
        self.assertEqual(
            m.propose_challenge(np.random.default_rng(0)),
            {"valid": False, "reason": "no_usable_axis"},
        )
        self.assertIsInstance(m.exploration_summary(), str)

    def test_no_domain_vocabulary_or_foreign_dependencies(self):
        tree = ast.parse(Path(pc.__file__).read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = (
                    [node.module]
                    if isinstance(node, ast.ImportFrom)
                    else [i.name for i in node.names]
                )
                for name in names:
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names | {"numpy"})
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for term in (
                    "coretemp",
                    "/proc/",
                    "/sys/",
                    "nvme",
                    "hwmon",
                    "celsius",
                    "thermal",
                    "rpm",
                    "cpu",
                    "qwen",
                    "fan",
                    "cluster",
                    "gpu",
                ):
                    self.assertNotIn(term, node.value.lower())


if __name__ == "__main__":
    unittest.main()
