"""Step 5A comparisons use only public forecasts and already lived observations."""

import hashlib
import importlib.util
from pathlib import Path

import numpy as np
import pytest


PLASTIC = Path(__file__).resolve().parents[1] / "core" / "plastic"
CORE = PLASTIC / "placenta_lifelong_core.py"


def leaf(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def xp():
    return leaf(PLASTIC / "placenta_experience.py")


def test_lifelong_schema_pin():
    assert hashlib.sha256(CORE.read_bytes()).hexdigest() == (
        "79099ce94feb07960645edd370869134edb5529432f881e048e5cdb50e1b49d7"
    )


def test_public_capture_is_prequential_and_bit_exact(xp):
    cls = leaf(CORE).LifelongBodyCore
    plain = cls(n_channels=6, n_actions=2, fit_cadence=16, seed=37)
    tapped = cls.from_state_bytes(plain.state_bytes())
    rng = np.random.default_rng(7)
    for tick in range(85):
        u, y = rng.random(2), rng.normal(size=6)
        y[0] += 9 * u[0]
        y[-1] = np.nan
        before = tapped.state_bytes()
        r, g, mask, c = xp.capture_pre_observation(tapped, u, 1.1, y)
        assert before == tapped.state_bytes()
        assert r.dtype == g.dtype == c.dtype == np.float32 and mask.dtype == bool
        assert r.shape == g.shape == c.shape == mask.shape == (6,)
        np.testing.assert_array_equal(mask, np.isfinite(y))
        np.testing.assert_array_equal(c, plain.action_weights.astype("f4"))
        assert np.isnan(r[-1]) and np.isnan(g[-1])
        if tick > 32:
            m, s = plain.predict_model("bma", u, 1.1)
            np.testing.assert_allclose(r[:-1], ((y - m) / np.hypot(y - m, s))[:-1], rtol=1e-6)

            def score(name, u=u, y=y):
                mu, sigma = plain.predict_model(name, u, 1.1)
                return -np.log(sigma) - np.log1p(((y - mu) / sigma) ** 2)

            np.testing.assert_allclose(g, score("A") - score("B"), atol=1e-6)
        plain.observe(u, 1.1, y)
        tapped.observe(u, 1.1, y)
    assert plain.state_bytes() == tapped.state_bytes()


def test_extremes_and_signed_affine_units(xp):
    class Model:
        action_weights = np.array([0.5, 0.1, 0.3, 0.3])

        def __init__(self, scale, shift):
            self.scale, self.shift = scale, shift

        def predict_model(self, key, u, dt):
            mean = dict(A=1, B=0, bma=0.5)[key]
            return mean * self.scale + self.shift, abs(self.scale) * 0.5

    v = np.array([0.25, 1.5, 1e300, np.inf])
    x = np.array([2.0, -3.0, -1.0, 1.0])
    a = xp.capture_pre_observation(Model(np.ones(4), 0), [], 1, v)
    b = xp.capture_pre_observation(Model(x, 4), [], 1, v * x + 4)
    assert (np.abs(a[0][:3]) < 1).all() and np.isfinite(a[1][:3]).all()
    np.testing.assert_allclose(a[0] * np.sign(x), b[0], atol=1e-10)
    np.testing.assert_allclose(a[1], b[1], atol=1e-10)
    assert not a[2][-1] and np.isnan(b[1][-1])


def test_opposite_comovement_and_duplicate_invariance(xp):
    a = np.array([[1, 1, -1, -1], [-1, -1, 1, 1]], float) / 2
    b = a[:, [0, 2, 1, 3]]

    def run(x, y):
        return xp.compare_intervals(x, x**2, np.isfinite(x), y, y**2, np.isfinite(y))

    first = run(a, b)
    assert first["mean_innovation_diff"] == 0
    assert first["comovement_distance"] > 0 and run(a, a)["comovement_distance"] == 0
    assert first["supported_pairs"] == 6
    assert first["top_comovement_shifts"][0]["support_a"] == 2
    assert first["top_comovement_shifts"][0]["cov_a"] == -first["top_comovement_shifts"][0]["cov_b"]
    order = [2, 1, 3, 0, 1]
    other = run(a[:, order], b[:, order])
    assert other["comovement_distance"] == pytest.approx(first["comovement_distance"], abs=1e-10)
    assert other["supported_pairs"] == first["supported_pairs"]


def test_joint_mask_not_marginal_centering_and_no_unsupported_pairs(xp):
    a = np.array([[0.1, 0.3, 0], [0.5, 0.9, 1], [0.99, 0, 0], [0, -0.8, 0]])
    b = a.copy()
    b[0, 1] = 0.9
    mask = np.array([[1, 1, 1], [1, 1, 0], [1, 0, 0], [0, 1, 0]], bool)
    out = xp.compare_intervals(a, a, mask, b, b, mask)
    assert out["supported_pairs"] == 1
    (pair,) = out["top_comovement_shifts"]
    assert pair["cov_a"] == pytest.approx(0.06) and pair["cov_b"] == pytest.approx(0)
    assert pair["delta_cov"] == pytest.approx(-0.06)
    assert {c["channel"] for c in out["top_channel_shifts"]} == {0, 1, 2}
    assert xp.compare_intervals(a, a, ~mask, b, b, ~mask)["comovement_distance"] is None
    moved = xp.moved_channels(a, a, mask, action_weights=np.arange(3) / 3, top_k=2)
    assert len(moved) == 2 and moved[0]["channel"] == 1
    assert moved[0]["support"] == 3 and moved[0]["action_weight"] == pytest.approx(1 / 3)
    assert xp.moved_channels(a, a, mask, top_k=0) == []


def test_interval_rank_past_only_strict_and_epoch_local(xp):
    rows = [
        dict(
            seq=i,
            ticks=i + 1,
            dt=0.5,
            regime=0,
            action_exposure=i % 2,
            innovation=x,
            coupled_excess=x,
            uncoupled_excess=1 - x,
        )
        for i, x in enumerate([0, 0.1, 0.3, 0.3, 0.2, 0.2, 0.2, 0.2, 0.9, 0.9])
    ]
    ref = xp.summarize_interval(rows, since_seq=5, as_of_seq=7)
    assert ref == dict(
        start_seq=6,
        end_seq=7,
        n_ticks=2,
        elapsed_s=1.0,
        hardware_epoch=0,
        lived_ticks=8,
        with_own_activity=0.2,
        with_own_activity_peak=0.2,
        with_own_activity_rank=1 / 3,
        without_own_activity=0.8,
        without_own_activity_peak=0.8,
        without_own_activity_rank=1 / 3,
        innovation_mean=0.2,
        innovation_peak=0.2,
        innovation_rank=1 / 3,
        reference_windows=3,
        own_activity_ticks=1,
        idle_ticks=1,
        slot_activity_ticks=[],
    )
    assert xp.summarize_interval(rows[:8], since_seq=5) == ref
    for row in rows[4:]:
        row.update(regime=1, innovation=np.nan)
    few = xp.summarize_interval(rows, since_seq=5, as_of_seq=7)
    assert few["reference_windows"] == 1 and few["with_own_activity_rank"] is None
    assert few["innovation_mean"] is None and few["innovation_rank"] is None
    assert xp.summarize_interval(rows, as_of_seq=-1)["n_ticks"] == 0


def test_experience_literal_guard_and_imports(xp):
    import ast
    import sys
    from tests.test_living_tissue_body_stream import _literal_violations

    tree = ast.parse(Path(xp.__file__).read_text())
    assert _literal_violations(tree, xp.CONSTANT_AUDIT) == []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(a.name in sys.stdlib_module_names | {"numpy"} for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module in sys.stdlib_module_names | {"numpy"}


def test_affine_comparison_independent_of_units_and_axis_order(xp):
    rng = np.random.default_rng(222)
    x = rng.integers(-8, 8, (50, 6)).astype(float)
    a = rng.integers(-2, 2, (50, 6))
    b = rng.integers(-2, 2, (50, 6))

    def run(scale, shift, order):
        class Forecast:
            action_weights = np.zeros(6)

            def predict_model(self, k, j, dt):
                v = {"A": a[j], "B": b[j], "bma": (a[j] + b[j]) / 2}[k]
                return (v * scale + shift)[order], abs(scale)[order]

        rows = [
            xp.capture_pre_observation(Forecast(), j, 1.0, (v * scale + shift)[order])
            for j, v in enumerate(x)
        ]
        r, g, mask, _ = map(np.stack, zip(*rows, strict=True))
        return xp.compare_intervals(r[:20], g[:20], mask[:20], r[20:], g[20:], mask[20:])

    baseline = run(np.ones(6), 0, np.arange(6))
    changed = run(np.array([-2.0, 4.0, 0.25, -0.5, 8.0, 1.0]), np.arange(6), rng.permutation(6))
    for k in ("comovement_distance", "mean_innovation_diff", "supported_pairs"):
        assert baseline[k] == pytest.approx(changed[k], abs=1e-10, rel=0)


def test_subnormal_forecast_uses_the_same_direction_as_ordinary_units(xp):
    class Forecast:
        action_weights = np.zeros(5)

        def predict_model(self, key, u, dt):
            return np.zeros(5), np.full(5, np.nextafter(0.0, 1.0))

    steps = np.array([0.0, 1.0, -1.0, 2.0, 3.0])
    r, g, mask, _ = xp.capture_pre_observation(Forecast(), [], 1.0, steps * np.nextafter(0.0, 1.0))
    np.testing.assert_allclose(r, steps / np.hypot(steps, 1.0), rtol=1e-7)
    assert mask.all() and (g == 0).all()


def test_first_reading_is_observed_but_has_no_innovation_even_if_late(xp):
    cls = leaf(CORE).LifelongBodyCore
    core = cls(n_channels=2, n_actions=1)
    u = np.zeros(1)
    for values in ([27.0, np.nan], [28.0, np.nan], [29.0, 21000.0]):
        before = core.state_bytes()
        r, g, mask, _ = xp.capture_pre_observation(core, u, 1.0, values)
        assert core.state_bytes() == before
        np.testing.assert_equal(mask, np.isfinite(values))
        assert np.isnan(r[1]) and np.isnan(g[1])
        if core.ticks == 0:
            assert np.isnan(r[0]) and np.isnan(g[0])
        if core.ticks == 2:
            assert np.isfinite(r[0])
        core.observe(u, 1.0, values)
    core.begin_new_regime()
    assert np.isnan(xp.capture_pre_observation(core, u, 1.0, values)[0]).all()


def test_slot_counts_obey_both_cuts_and_keep_overlap(xp):
    rows = [
        dict(seq=i, ticks=i + 1, dt=1.0, regime=0, action_u=np.asarray(u), action_exposure=sum(u))
        for i, u in enumerate(
            [[1, 1, 1, 1], [0.1, 0, 0.7, 0], [1, 0, 0, 0.2], [0, 0, 0, 0], [1, 1, 1, 1]]
        )
    ]
    stats = xp.summarize_interval(rows, since_seq=0, as_of_seq=3)
    assert stats["slot_activity_ticks"] == [2, 0, 1, 1]
    assert stats["own_activity_ticks"] == 2 and stats["idle_ticks"] == 1
    assert xp.summarize_interval(rows, since_seq=4)["slot_activity_ticks"] == [0] * 4
    assert xp.summarize_interval([])["slot_activity_ticks"] == []
