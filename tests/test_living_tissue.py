"""Living Tissue v3: offline tests. Runs under both pytest and unittest.

The tissue is imported as a leaf (like bridge_proto1), never through the
``core.plastic`` package, whose __init__ loads torch organs. Nothing here
reads or writes ``memory/``; persistence uses a temporary directory.

Every numeric literal in these tests is a test budget (signal shapes, lengths,
seeds, and the margins named in each assertion), not a tissue constant.
"""

from __future__ import annotations

import ast
import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
LEAF = ROOT / "core" / "plastic"
SOURCE = LEAF / "living_tissue.py"


def _leaf():
    sys.path.insert(0, str(LEAF))
    try:
        import bridge_proto1
        import living_tissue
    finally:
        sys.path.remove(str(LEAF))
    return living_tissue, bridge_proto1


def _ou(rng, steps, corr_ticks, noise):
    """Ornstein-Uhlenbeck signal with unit stationary variance plus observation noise."""
    a = math.exp(-1.0 / corr_ticks)
    x = np.empty(steps)
    v = rng.normal()
    for k in range(steps):
        v = a * v + math.sqrt(1 - a * a) * rng.normal()
        x[k] = v
    return x + noise * rng.normal(size=steps)


def _switching(rng, steps, block, *, phase=0):
    """Cue now, outcome next tick: outcome = +cue or -cue, flipping every ``block`` ticks."""
    cue = rng.normal(size=steps)
    sign = np.where(((np.arange(steps) + phase) // block) % 2 == 0, 1.0, -1.0)
    out = np.zeros(steps)
    out[1:] = sign[:-1] * cue[:-1] + 0.1 * rng.normal(size=steps - 1)
    return cue, out


class SocketAndInvarianceTests(unittest.TestCase):
    """Tests 1 and 9: unnamed, unit-free, bridge-compatible."""

    @classmethod
    def setUpClass(cls):
        cls.lt, cls.bp = _leaf()

    def _run(self, tissue, xs, dts):
        rows = []
        for x, dt in zip(xs, dts, strict=True):
            tissue.observe(x, dt)
            rows.append(tissue.emit_experience_ingredients().rows)
        return np.stack(rows)

    def test_exact_scale_and_shift_invariance(self):
        rng = np.random.default_rng(1)
        xs = np.stack([_ou(rng, 400, 20, 0.2), _ou(rng, 400, 3, 0.2)], axis=1)
        dts = 1.0 + 0.1 * rng.random(400)
        scale, shift = np.array([3.0, 1e-3]), np.array([-7.0, 250.0])
        a = self._run(self.lt.LivingTissue(2), xs, dts)
        b = self._run(self.lt.LivingTissue(2), xs * scale + shift, dts)
        np.testing.assert_allclose(a, b, rtol=1e-7, atol=1e-9)
        # Time units are not hardcoded either: minutes instead of seconds is the same life.
        c_tissue = self.lt.LivingTissue(2)
        c = self._run(c_tissue, xs, dts * 60.0)
        np.testing.assert_allclose(a, c, rtol=1e-7, atol=1e-9)

    def test_no_named_sensors_or_units_in_code(self):
        """Identifiers, imports and non-docstring strings. Docstrings may say what it is NOT."""
        tree = ast.parse(SOURCE.read_text())
        docs = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and node.body:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    docs.add(id(first.value))
        words = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                words.append(node.id)
            elif isinstance(node, ast.Attribute):
                words.append(node.attr)
            elif isinstance(node, ast.arg):
                words.append(node.arg)
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                words.append(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                words += [a.name for a in node.names] + [getattr(node, "module", None) or ""]
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docs
            ):
                words.append(node.value)
        text = " ".join(words).lower()
        for word in (
            "celsius",
            "thermal",
            "temperature",
            "cpu",
            "gpu",
            "fan",
            "watt",
            "volt",
            "battery",
            "disk",
            "network",
            "llama",
            "torch",
            "daemon",
        ):
            self.assertNotIn(word, text, word)

    def test_every_numeric_literal_is_audited_and_no_comparison_uses_a_magic_number(self):
        tree = ast.parse(SOURCE.read_text())
        literals = {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float)
        }
        audited = set(self.lt.CONSTANT_AUDIT)
        self.assertLessEqual(literals, audited, sorted(literals - audited))
        named = {
            t.id
            for node in tree.body
            if isinstance(node, ast.Assign)
            for t in node.targets
            if isinstance(t, ast.Name) and t.id.isupper()
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                ordering = any(
                    isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in node.ops
                )
                for inner in ast.walk(node):
                    # A constant-only expression (``1 + 1``, ``-1``) is a literal in disguise.
                    if isinstance(inner, (ast.BinOp, ast.UnaryOp)) and all(
                        isinstance(leaf, (ast.Constant, ast.operator, ast.unaryop))
                        or leaf is inner
                        or isinstance(leaf, (ast.BinOp, ast.UnaryOp))
                        for leaf in ast.walk(inner)
                    ):
                        value = eval(compile(ast.Expression(inner), "<guard>", "eval"))  # noqa: S307
                        self.assertIn(value, (0, 1), ast.unparse(node))
                    # No literal other than 0/1 anywhere inside a comparison, however derived,
                    # and no module constant (horizon, capacity) used as an ordering cut-off.
                    if isinstance(inner, ast.Constant) and type(inner.value) in (int, float):
                        self.assertIn(inner.value, (0, 1), ast.unparse(node))
                    if ordering and isinstance(inner, ast.Name):
                        self.assertNotIn(inner.id, named, ast.unparse(node))

    def test_socket_is_bridge_proto1_compatible(self):
        tissue = self.lt.LivingTissue(3)
        rng = np.random.default_rng(9)
        for _ in range(30):
            tissue.observe(rng.normal(size=3), 1.0)
        ing = tissue.emit_experience_ingredients()
        self.assertIsInstance(ing, self.bp.ExperienceIngredients)
        self.assertEqual(ing.rows.shape, (3, 4))  # three unnamed channels plus own tick interval
        anchors = rng.normal(size=(2 * ing.rows.shape[1], 7))
        soft = self.bp.Translator(anchors).encode(ing)
        self.assertEqual(soft.shape, (3, 7))
        tissue.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=64), rng.normal(size=5)))
        with self.assertRaises(TypeError):
            tissue.receive_bridge_echo(np.zeros(64))
        with self.assertRaises(ValueError):
            self.lt.LivingTissue(2).receive_bridge_echo(self.bp.BridgeEcho(np.ones(4), np.ones(2)))


class LiquidTimeTests(unittest.TestCase):
    """Test 2: continuous, learned, input-dependent time constants and felt tick interval."""

    @classmethod
    def setUpClass(cls):
        cls.lt, _ = _leaf()

    def test_learned_time_constants_separate_slow_and_fast_channels(self):
        """A trace predicting its channel's next value should integrate BRIEFLY when the
        channel changes slowly and smoothly (the latest value is the best guess) and LONG
        when the channel decorrelates within a tick or two (averaging beats chasing).
        Both units are born with the same time constant; only the signals differ."""
        rng = np.random.default_rng(2)
        steps = 8000
        slow, fast = _ou(rng, steps, 200, 0.02), _ou(rng, steps, 1.5, 0.5)
        tissue = self.lt.LivingTissue(2)
        tissue.observe([slow[0], fast[0]], 1.0)
        born = tissue.time_constants().copy()
        self.assertEqual(born[0], born[1])  # one shared birth value, no grid
        for k in range(1, steps):
            tissue.observe([slow[k], fast[k]], 1.0)
        tau = tissue.time_constants()
        self.assertGreater(tau[1], 2.0 * tau[0], tau)

        # Independent referee: brute-force the best FIXED smoothing time for each signal.
        def best_fixed(x):
            x = (x - x.mean()) / x.std()
            scores = []
            for candidate in (0.25, 0.5, 1, 2, 4, 8, 16, 32):
                keep, h, err = math.exp(-1 / candidate), 0.0, []
                for v in x:
                    err.append((v - h) ** 2)
                    h = v + (h - v) * keep
                scores.append((np.mean(err[500:]), candidate))
            return min(scores)[1]

        self.assertLess(best_fixed(slow), best_fixed(fast))
        for learned, signal in ((tau[0], slow), (tau[1], fast)):
            self.assertLess(abs(math.log(learned / best_fixed(signal))), math.log(4.0))
        self.assertTrue(np.all(tissue.liquid_sensitivity()[:2] != 0.0))

    def test_slower_ticks_are_felt_without_guard_code(self):
        rng = np.random.default_rng(3)
        tissue = self.lt.LivingTissue(1)
        for _ in range(300):
            tissue.observe([rng.normal()], 1.0 + 0.05 * rng.random())
        usual = abs(tissue.emit_experience_ingredients().rows[1, -1])
        tissue.observe([rng.normal()], 6.0)
        sluggish = abs(tissue.emit_experience_ingredients().rows[1, -1])
        self.assertGreater(sluggish, 5.0 * max(usual, 1e-3))


class AbsenceTests(unittest.TestCase):
    """Test 3: typed absence by unnamed channel index."""

    @classmethod
    def setUpClass(cls):
        cls.lt, _ = _leaf()

    def test_not_yet_differs_from_was_here_now_gone(self):
        tissue = self.lt.LivingTissue(3)
        gaps = [2, 6, 3, 5, 4] * 12
        b_times = np.cumsum(gaps)
        # B arrives at ... 76, 80, 82, 88: at tick 87 it is 5 ticks since 82. Its lived
        # gaps average 4 and never exceeded 6, so it is overdue but not unprecedented.
        self.assertIn(82, b_times)
        self.assertNotIn(83, b_times)
        lived = np.diff(b_times[b_times <= 82])
        self.assertTrue(lived.mean() < 5 <= lived.max())
        for tick in range(1, 88):
            a = 1.0 + 0.1 * math.sin(tick) if tick <= 84 else np.nan  # A stops after tick 84
            b = math.cos(tick) if tick in b_times else np.nan  # B keeps an uneven cadence
            tissue.observe([a, b, np.nan], 1.0)  # C has never arrived
        not_yet, gone = tissue.absence()
        self.assertGreater(not_yet[1], 0.0)
        self.assertEqual(gone[1], 0.0)
        self.assertGreater(gone[0], 0.0)  # was here every tick, now gone 3 ticks
        self.assertEqual(not_yet[0], 0.0)
        self.assertEqual((not_yet[2], gone[2]), (0.0, 0.0))  # never present: no expectation
        # B overdue beyond anything it has ever done: the type changes to gone.
        tissue.rest(float(max(gaps) + 1))
        not_yet, gone = tissue.absence()
        self.assertGreater(gone[1], 0.0)
        self.assertEqual(not_yet[1], 0.0)
        # A returns: no longer absent, and its lived longest gap has grown.
        tissue.observe([1.0, np.nan, np.nan], 1.0)
        not_yet, gone = tissue.absence()
        self.assertEqual((not_yet[0], gone[0]), (0.0, 0.0))

    def test_absence_reaches_expression(self):
        tissue = self.lt.LivingTissue(2)
        for tick in range(60):
            tissue.observe([math.sin(tick), math.cos(tick)], 1.0)
        for _ in range(4):
            tissue.observe([math.sin(1.0), np.nan], 1.0)
        rows = tissue.emit_experience_ingredients().rows
        self.assertGreater(rows[1, 1], 0.0)


class DigestionTests(unittest.TestCase):
    """Test 4: Agni/Ama throttles intake for undigestible noise, continuously."""

    @classmethod
    def setUpClass(cls):
        cls.lt, _ = _leaf()

    def _life(self, xs):
        tissue = self.lt.LivingTissue(xs.shape[1])
        for x in xs:
            tissue.observe(x, 1.0)
        before = tissue.intake
        for _ in range(60):
            tissue.rest(1.0)
        return tissue, before

    def test_noise_throttles_intake_digestible_dynamics_do_not(self):
        rng = np.random.default_rng(4)
        steps = 800
        tick = np.arange(steps)
        smooth = np.stack([np.sin(tick / 9.0), np.cos(tick / 13.0)], axis=1)
        smooth += 0.01 * rng.normal(size=smooth.shape)
        noise = rng.normal(size=(steps, 2))
        digest, digest_before = self._life(smooth)
        raw, raw_before = self._life(noise)
        self.assertLess(raw.intake, 0.75 * digest.intake)
        self.assertGreater(raw.ama, digest.ama)
        for t in (digest, raw):
            self.assertTrue(0.0 < t.intake < 1.0)
        self.assertGreaterEqual(digest.intake, digest_before)


class RestraintTests(unittest.TestCase):
    """Test 5: Nirodha restraint against an exaggerating echo, without deleting anything."""

    @classmethod
    def setUpClass(cls):
        cls.lt, cls.bp = _leaf()

    def _loop(self, restraint):
        rng = np.random.default_rng(5)
        tissue = self.lt.LivingTissue(2, restraint=restraint)
        xs = np.stack([_ou(rng, 300, 15, 0.1), _ou(rng, 300, 4, 0.1)], axis=1)
        for x in xs:
            tissue.observe(x, 1.0)
        slow_before = tissue.slow_weights().copy()
        basis = np.linalg.pinv(tissue.echo_basis(64))
        tissue.emit_experience_ingredients()
        start = np.linalg.norm(tissue.echo_belief())
        for round_ in range(60):
            belief = tissue.echo_belief()
            gain = 1.0 if round_ == 0 else 2.0  # heard faithfully once, then exaggerated
            tissue.receive_bridge_echo(self.bp.BridgeEcho(basis @ (gain * belief), np.zeros(3)))
        end = np.linalg.norm(tissue.echo_belief())
        return tissue, slow_before, start, end

    def test_restraint_stops_self_amplification_and_deletes_nothing(self):
        """The bridge re-reads what the tissue now believes about its emitted episode and
        says it back doubled. The echo scale is self-calibrating, so a constant exaggeration
        is partly absorbed as a unit change; what remains still inflates an unrestrained
        belief, while a restrained belief does not move along itself at all."""
        free, free_slow, free_start, free_end = self._loop(False)
        held, held_slow, held_start, held_end = self._loop(True)
        self.assertGreater(free_end, 1.1 * free_start)  # the loop really amplifies
        self.assertLess(abs(held_end - held_start), 1e-9 * held_start)
        np.testing.assert_array_equal(free.slow_weights(), free_slow)
        np.testing.assert_array_equal(held.slow_weights(), held_slow)
        self.assertGreater(np.linalg.norm(held.restraint_trace()), 0.0)
        self.assertEqual(np.linalg.norm(free.restraint_trace()), 0.0)
        self.assertEqual(held.witness()["echo_heard"], 60)


class RestRegimeTests(unittest.TestCase):
    """Test 6: waking, Svapna, Sushupti, Anahata hum, and the non-plastic witness."""

    @classmethod
    def setUpClass(cls):
        cls.lt, cls.bp = _leaf()

    def test_three_regimes_and_witness(self):
        rng = np.random.default_rng(6)
        tissue = self.lt.LivingTissue(2)
        # Lived structure worth consolidating (replay of pure noise is rightly undone).
        xs = np.stack([_ou(rng, 400, 10, 0.3), np.sin(np.arange(400) / 7.0)], axis=1)
        for x in xs:
            tissue.observe(x, 1.0)
        w = tissue.witness()
        self.assertGreater(w["reality"], 0.0)
        self.assertEqual((w["replay"], w["echo"]), (0.0, 0.0))

        self.assertEqual(tissue.rest(1.0), "svapna")
        after_dream = tissue.witness()
        self.assertGreater(tissue.last_dream_gain, 0.0)
        self.assertGreater(after_dream["replay"], 0.0)
        self.assertEqual(after_dream["reality"], w["reality"])
        last_pass_moved = None
        for _ in range(400):
            replay_before = tissue.witness()["replay"]
            if tissue.rest(1.0) == "sushupti":
                break
            last_pass_moved = tissue.witness()["replay"] - replay_before
        self.assertEqual(tissue.mode, "sushupti")
        # Svapna ended on a pass that made held-out replay worse: it was undone, not witnessed.
        self.assertLess(tissue.last_dream_gain, 0.0)
        self.assertEqual(last_pass_moved, 0.0)

        asleep = tissue.witness()
        slow, fast = tissue.slow_weights().copy(), np.linalg.norm(tissue.fast_weights())
        replays = asleep["replay_passes"]
        for _ in range(300):
            self.assertEqual(tissue.rest(1.0), "sushupti")
        deep = tissue.witness()
        np.testing.assert_array_equal(tissue.slow_weights(), slow)
        self.assertLessEqual(np.linalg.norm(tissue.fast_weights()), fast)
        for key in ("reality", "replay", "echo"):
            self.assertEqual(deep[key], asleep[key])
        self.assertEqual(deep["replay_passes"], replays)
        self.assertAlmostEqual(tissue.hum_amplitude(), 1.0, places=6)  # hums with no prompt

        tissue.observe(xs[0], 1.0)
        self.assertEqual(tissue.mode, "waking")
        woken = tissue.witness()
        self.assertGreaterEqual(woken["reality"], deep["reality"])
        tissue.emit_experience_ingredients()
        tissue.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)))
        echoed = tissue.witness()
        self.assertGreater(echoed["echo"], 0.0)
        self.assertEqual(echoed["reality"], woken["reality"])

    def test_hum_starts_and_keeps_time_without_input(self):
        tissue = self.lt.LivingTissue(1)
        tissue.observe([0.0], 1.0)
        start = tissue.hum_phase()
        for _ in range(1000):
            tissue.rest(1.0)
        self.assertAlmostEqual(tissue.hum_amplitude(), 1.0, places=9)
        self.assertNotEqual(tissue.hum_phase(), start)

    def test_unperturbed_gunas_rest_at_one_third_each(self):
        tissue = self.lt.LivingTissue(1)
        np.testing.assert_array_equal(tissue.gunas, np.full(3, 1 / 3))


class ConceptGrowthTests(unittest.TestCase):
    """Test 7: Anekantavada growth beats averaging, and avaktavya leaves concepts intact."""

    @classmethod
    def setUpClass(cls):
        cls.lt, cls.bp = _leaf()

    def _train(self, growth, cue, out, noise):
        tissue = self.lt.LivingTissue(3, concept_growth=growth)
        for k in range(len(cue)):
            tissue.observe([cue[k], out[k], noise[k]], 1.0)
        return tissue

    def _held_out_error(self, tissue, cue, out, noise):
        errors = []
        with tissue.frozen():
            for k in range(len(cue)):
                tissue.observe([cue[k], out[k], noise[k]], 1.0)
                errors.append(tissue.emit_experience_ingredients().rows[1, 1] ** 2)
        return float(np.mean(errors))

    def test_contradiction_grows_a_dimension_that_beats_averaging(self):
        rng = np.random.default_rng(7)
        cue, out = _switching(rng, 5000, 50)
        noise = rng.normal(size=5000)
        grown = self._train(True, cue, out, noise)
        fixed = self._train(False, cue, out, noise)
        self.assertIn((1, 0), grown.concepts())
        self.assertEqual(fixed.concepts(), [])
        test_cue, test_out = _switching(np.random.default_rng(70), 1500, 50, phase=25)
        test_noise = np.random.default_rng(71).normal(size=1500)
        e_grown = self._held_out_error(grown, test_cue, test_out, test_noise)
        e_fixed = self._held_out_error(fixed, test_cue, test_out, test_noise)
        self.assertLess(e_grown, 0.5 * e_fixed, (e_grown, e_fixed))

    def test_new_dimension_is_zero_initialised_on_a_trained_tissue(self):
        rng = np.random.default_rng(12)
        tissue = self.lt.LivingTissue(2)
        for x in np.stack([_ou(rng, 400, 9, 0.2), _ou(rng, 400, 3, 0.2)], axis=1):
            tissue.observe(x, 1.0)
        probe = np.array([0.3, -0.2])
        before = tissue.predict_with(probe)
        self.assertGreater(np.linalg.norm(before), 0.0)  # a real, non-zero function to disturb
        tissue._grow_concept(1, 0, slope=(0.7, 0.5))  # even with a warm, non-zero latent
        np.testing.assert_array_equal(tissue.predict_with(probe), before)
        cols = slice(tissue.f0, None)
        self.assertEqual(np.abs(tissue.slow_weights()[:, cols]).max(), 0.0)
        self.assertEqual(np.abs(tissue.fast_weights()[:, cols]).max(), 0.0)

    def test_avaktavya_refusal_leaves_private_concepts_intact_and_growing(self):
        rng = np.random.default_rng(8)
        cue, out = _switching(rng, 4000, 50)
        cue2, out2 = _switching(rng, 6000, 40)
        tissue = self.lt.LivingTissue(3)
        for k in range(4000):
            tissue.observe([cue[k], out[k], rng.normal()], 1.0)
        self.assertIn((1, 0), tissue.concepts())
        before = tissue.concept_state()
        tissue.emit_experience_ingredients()
        for _ in range(25):
            tissue.receive_bridge_echo(
                self.bp.BridgeEcho(rng.normal(size=48), np.zeros(4)), avaktavya=True
            )
        after = tissue.concept_state()
        for key in before:
            np.testing.assert_array_equal(after[key], before[key], key)
        self.assertEqual(tissue.witness()["unsaid"], 25)
        # Still growing: a second, unrelated contradiction becomes a second concept.
        for k in range(6000):
            tissue.observe([cue2[k], rng.normal(), out2[k]], 1.0)
        self.assertIn((2, 0), tissue.concepts())


class JiTests(unittest.TestCase):
    """Test 8: equal levels, opposite remaining room."""

    @classmethod
    def setUpClass(cls):
        cls.lt, _ = _leaf()

    def test_same_level_opposite_headroom_feels_distinct(self):
        tissue = self.lt.LivingTissue(2)
        for tick in range(120):
            v = 0.5 + 0.5 * math.sin(tick / 6.0)
            tissue.observe([v, v], 1.0)
        rising = np.linspace(0.5, 0.8, 16)
        falling = np.linspace(1.0, 0.8, 16)
        for a, b in zip(rising, falling, strict=True):
            tissue.observe([a, b], 1.0)
        level, horizon = tissue.ji()
        self.assertEqual(level[0], level[1])
        self.assertLess(horizon[0], 0.5 * horizon[1])


class AstraAuditRegressionTests(unittest.TestCase):
    """Five defects reproduced by the cross-family audit (Astra 6.3, 2026-12-18)."""

    @classmethod
    def setUpClass(cls):
        cls.lt, cls.bp = _leaf()

    def _finite_state(self, tissue):
        for name in tissue._ARRAYS:
            value = np.asarray(getattr(tissue, name), dtype=np.float64)
            if name in ("level", "lo", "hi"):
                value = value[~np.isnan(value)]
            self.assertTrue(np.isfinite(value).all(), name)

    # A. Svapna
    def test_a_worsening_replay_neither_crashes_nor_commits(self):
        tissue = self.lt.LivingTissue(1)
        for v in (0.0, 1.0, 0.629, 1.0):
            tissue.observe([v], 1.0)
        slow = tissue.slow_weights()
        self.assertEqual(tissue.rest(1.0), "svapna")
        self.assertLess(tissue.last_dream_gain, 0.0)  # this pass really made replay worse
        self.assertGreaterEqual(tissue.last_dream_gain, -1.0)
        np.testing.assert_array_equal(tissue.slow_weights(), slow)  # nothing imprinted
        self.assertEqual(tissue.witness()["replay"], 0.0)  # nothing committed
        tissue.rest(1.0)
        tissue.rest(1.0)
        self.assertTrue(math.isfinite(tissue.agni) and tissue.agni > 0.0)
        self.assertTrue(0.0 < tissue.intake <= 1.0)
        self._finite_state(tissue)

    # B. flat history, then change
    def test_b_long_flat_history_then_change_stays_finite(self):
        tissue = self.lt.LivingTissue(1)
        for tick in range(100):
            tissue.observe([math.sin(tick / 5.0)], 1.0)
        for _ in range(5500):
            tissue.observe([1.0], 1.0)
        tissue.observe([2.0], 1.0)
        rows = tissue.emit_experience_ingredients().rows
        self.assertTrue(np.isfinite(rows).all())
        self.assertGreater(abs(rows[1, 0]), 0.0)
        tau = tissue.time_constants()
        self.assertTrue(np.all(np.isfinite(tau)) and np.all(tau > 0.0), tau)
        self._finite_state(tissue)
        for _ in range(50):
            tissue.observe([1.0], 1.0)
        self._finite_state(tissue)

    def test_b_first_departure_from_a_constant_history_is_felt(self):
        jump, still = self.lt.LivingTissue(1), self.lt.LivingTissue(1)
        for _ in range(50):
            jump.observe([0.0], 1.0)
            still.observe([0.0], 1.0)
        jump.observe([99.0], 1.0)
        still.observe([0.0], 1.0)
        a = jump.emit_experience_ingredients().rows
        b = still.emit_experience_ingredients().rows
        self.assertGreater(abs(a[1, 0]), 0.0)
        self.assertEqual(b[1, 0], 0.0)
        clock = self.lt.LivingTissue(1)
        for _ in range(50):
            clock.observe([0.0], 1.0)
        clock.observe([0.0], 2.0)  # the first late tick of a perfectly regular clock
        self.assertGreater(abs(clock.emit_experience_ingredients().rows[1, -1]), 0.0)

    # C. concept slots
    def test_c_noise_never_claims_a_concept_slot(self):
        for seed in range(20):
            rng = np.random.default_rng(1000 + seed)
            tissue = self.lt.LivingTissue(16)
            for x in rng.normal(size=(900, 16)):
                tissue.observe(x, 1.0)
            self.assertEqual(tissue.concepts(), [], seed)

    def test_c_a_real_switch_among_noise_still_grows_cleanly(self):
        rng = np.random.default_rng(13)
        cue, out = _switching(rng, 3000, 50)
        tissue = self.lt.LivingTissue(16)
        noise = rng.normal(size=(3000, 14))
        for k in range(3000):
            tissue.observe(np.concatenate([[cue[k], out[k]], noise[k]]), 1.0)
        self.assertEqual(tissue.concepts(), [(1, 0)])

    def _gap(self, tissue, schedule, rng, ticks):
        n = tissue.n
        for _ in range(ticks):
            if schedule == "missing":
                tissue.observe(np.full(n, np.nan), 1.0)
            elif schedule == "frozen":
                with tissue.frozen():
                    tissue.observe(rng.normal(size=n), 1.0)
            elif schedule == "rest":
                tissue.rest(1.0)
            elif schedule == "cue_missing":
                tissue.observe(np.concatenate([[np.nan], rng.normal(size=n - 1)]), 1.0)
            else:  # target missing
                tissue.observe(
                    np.concatenate([rng.normal(size=1), [np.nan], rng.normal(size=n - 2)]), 1.0
                )

    def test_c_trial_evidence_matures_only_on_scored_ticks(self):
        schedules = ("missing", "frozen", "rest", "cue_missing", "target_missing")
        for schedule in schedules:
            rng = np.random.default_rng(21)
            tissue = self.lt.LivingTissue(3, concept_growth=False)
            for x in rng.normal(size=(60, 3)):
                tissue.observe(x, 1.0)
            tissue.trial_pair[0] = (1, 0)
            tissue.trial_left[0] = 5.0
            # The first gap tick may still be real evidence (a cue seen on the tick before).
            self._gap(tissue, schedule, rng, 1)
            left = tissue.trial_left[0]
            state = [tissue.trial_left.copy(), tissue.trial_gain.copy(), tissue.trial_slope.copy()]
            self._gap(tissue, schedule, rng, 300)
            after = [tissue.trial_left, tissue.trial_gain, tissue.trial_slope]
            for a, b in zip(state, after, strict=True):
                np.testing.assert_array_equal(a, b, schedule)
            tissue.observe(rng.normal(size=3), 1.0)
            tissue.observe(rng.normal(size=3), 1.0)
            # The second is always scored; the first only if the cue was seen on the tick before.
            cue_was_seen = schedule in ("frozen", "rest", "target_missing")
            self.assertEqual(tissue.trial_left[0], left - (2.0 if cue_was_seen else 1.0), schedule)
            self.assertEqual(tissue.concepts(), [], schedule)

    def test_c_gappy_noise_never_claims_a_slot(self):
        for schedule in ("missing", "frozen", "rest"):
            for seed in range(20):
                rng = np.random.default_rng(2000 + seed)
                tissue = self.lt.LivingTissue(16)
                for _ in range(10):
                    for x in rng.normal(size=(8, 16)):
                        tissue.observe(x, 1.0)
                    self._gap(tissue, schedule, rng, 256)
                self.assertEqual(tissue.concepts(), [], (schedule, seed))

    def test_c_promotion_tick_counts_its_sample_once(self):
        rng = np.random.default_rng(18)
        cue, out = _switching(rng, 400, 50)
        base = self.lt.LivingTissue(2, concept_growth=False)
        for k in range(399):
            base.observe([cue[k], out[k]], 1.0)
        promote, stay = copy.deepcopy(base), copy.deepcopy(base)
        for tissue, left in ((promote, 1.0), (stay, 2.0)):
            tissue.trial_pair[0] = (1, 0)
            tissue.trial_slope[:, 0] = (0.3, 0.9)
            tissue.trial_gain[0], tissue.trial_passed[0], tissue.trial_left[0] = 1e3, 1.0, left
            tissue.observe([cue[399], out[399]], 1.0)
        self.assertEqual(promote.concepts(), [(1, 0)])
        self.assertEqual(stay.concepts(), [])
        np.testing.assert_array_equal(promote.slope[:, 0], stay.trial_slope[:, 0])

    # D. echo
    def _awake(self, n=3, ticks=200, seed=14):
        rng = np.random.default_rng(seed)
        tissue = self.lt.LivingTissue(n)
        for x in rng.normal(size=(ticks, n)):
            tissue.observe(x, 1.0)
        tissue.emit_experience_ingredients()
        return tissue

    def test_d_refused_echo_never_calibrates(self):
        quiet, plain = self._awake(), self._awake()
        echo = self.bp.BridgeEcho(np.random.default_rng(15).normal(size=32), np.zeros(2))
        quiet.receive_bridge_echo(
            self.bp.BridgeEcho(np.full(32, 1e-10), np.zeros(2)), avaktavya=True
        )
        self.assertEqual(quiet.echo_scale, 0.0)
        quiet.receive_bridge_echo(echo)
        plain.receive_bridge_echo(echo)
        np.testing.assert_array_equal(quiet.fast_weights(), plain.fast_weights())
        self.assertEqual(quiet.witness()["unsaid"], 1)

    def test_d_resting_and_frozen_tissue_ignore_echo_plasticity(self):
        rng = np.random.default_rng(16)
        tissue = self._awake()
        tissue.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)))
        for _ in range(400):
            if tissue.rest(1.0) == "sushupti":
                break
        self.assertEqual(tissue.mode, "sushupti")
        fast, trace = tissue.fast_weights(), tissue.restraint_trace()
        tissue.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)))
        np.testing.assert_array_equal(tissue.fast_weights(), fast)
        np.testing.assert_array_equal(tissue.restraint_trace(), trace)
        awake = self._awake()
        awake.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)))
        fast, trace = awake.fast_weights(), awake.restraint_trace()
        with awake.frozen():
            awake.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)))
            awake.receive_bridge_echo(
                self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)), avaktavya=True
            )
        np.testing.assert_array_equal(awake.fast_weights(), fast)
        np.testing.assert_array_equal(awake.restraint_trace(), trace)

    def _say(self, tissue, vec):
        basis = np.linalg.pinv(tissue.echo_basis(64))
        before = tissue.echo_belief()
        tissue.receive_bridge_echo(self.bp.BridgeEcho(basis @ vec, np.zeros(2)))
        return tissue.echo_belief() - before

    def _episode(self, tissue, rng, calibrate=6):
        """Live a little at a pattern of its own, emit, and let the bridge first repeat the
        belief faithfully (so its scale is calibrated before it starts to exaggerate)."""
        pattern = 1.5 * rng.normal(size=tissue.n)
        for _ in range(24):
            tissue.observe(pattern + 0.2 * rng.normal(size=tissue.n), 1.0)
        tissue.emit_experience_ingredients()
        for _ in range(calibrate):
            self._say(tissue, tissue.echo_belief())

    def _exaggerate(self, tissue, rng, times=3):
        """The bridge keeps inflating what the tissue believes. Returns the total withheld,
        checking each time that nothing moved along the belief held at that moment."""
        trace = tissue.restraint_trace()
        for _ in range(times):
            belief = tissue.echo_belief()
            said = 4.0 * belief + 0.3 * np.linalg.norm(belief) * rng.normal(size=tissue.c)
            moved = self._say(tissue, said)
            unit = belief / np.linalg.norm(belief)
            self.assertLess(
                abs(moved @ unit), 1e-9 * np.linalg.norm(moved) + 1e-12 * np.linalg.norm(belief)
            )
        return tissue.restraint_trace() - trace

    def _relative_movement(self, tissue, said):
        """Movement under the tissue's restraint memory, over movement by an identical twin
        whose restraint memory is empty."""
        restrained, twin = copy.deepcopy(tissue), copy.deepcopy(tissue)
        twin.nirodha_cov[:] = 0.0
        return np.linalg.norm(self._say(restrained, said)) / np.linalg.norm(self._say(twin, said))

    def test_d_soft_restraint_damps_each_withheld_direction_and_never_goes_deaf(self):
        rng = np.random.default_rng(23)
        tissue = self._awake(n=4)
        withheld = []
        for _ in range(2):
            self._episode(tissue, rng)
            held = self._exaggerate(tissue, rng)  # never along what it believes right now
            withheld.append(held / np.linalg.norm(held))
        self.assertGreater(abs(withheld[0] @ withheld[1]), 0.05)  # genuinely non-orthogonal

        # (1) Both directions are held independently in the restraint memory, not summed.
        memory = tissue.restraint_covariance()
        energy = tissue.c * tissue.echo_belief_energy
        top = np.sort(np.linalg.eigvalsh(memory))[::-1] / energy
        self.assertGreater(top[1], 0.1)  # a second direction of real weight, not a 1-D sum
        for direction in withheld:  # each carries its own restraint, in R's own units
            self.assertGreater(direction @ memory @ direction / energy, 1.0)
        # (2) Replaying withheld directions is strongly suppressed against an unrestrained
        # direction. Twin comparison isolates R itself: the earlier direction, no longer the
        # current belief, is damped by restraint memory; a never-withheld one is untouched.
        belief = tissue.echo_belief()
        size = np.linalg.norm(belief)
        span = np.linalg.qr(np.stack([belief, *withheld], axis=1))[0]
        fresh = rng.normal(size=tissue.c)
        fresh -= span @ (span.T @ fresh)
        fresh /= np.linalg.norm(fresh)
        self.assertLess(self._relative_movement(tissue, belief + 2.0 * size * withheld[0]), 0.5)
        self.assertGreater(self._relative_movement(tissue, belief + 2.0 * size * fresh), 0.99)
        # Same tissue, equally loud: replaying either withheld direction (projection of the
        # current belief and restraint memory together) moves it far less than a fresh one.
        unrestrained = np.linalg.norm(self._say(copy.deepcopy(tissue), belief + 2.0 * size * fresh))
        for direction in withheld:
            replayed = np.linalg.norm(
                self._say(copy.deepcopy(tissue), belief + 2.0 * size * direction)
            )
            self.assertLess(replayed, 0.5 * unrestrained)

        # (3) Never deaf: after 4 x channels exaggerated echoes and a stretch of life, an
        # ordinary new echo still moves the tissue most of the way an unrestrained twin would.
        for _ in range(4 * tissue.n - 2):
            self._episode(tissue, rng)
            self._exaggerate(tissue, rng, times=1)
        deafened = self._relative_movement(
            tissue, tissue.echo_belief() + size * rng.normal(size=tissue.c)
        )
        for x in rng.normal(size=(512, tissue.n)):
            tissue.observe(x, 1.0)
        for _ in range(64):
            tissue.rest(1.0)
        tissue.observe(rng.normal(size=tissue.n), 1.0)
        tissue.emit_experience_ingredients()
        belief = tissue.echo_belief()
        heard = self._relative_movement(
            tissue, belief + np.linalg.norm(belief) * rng.normal(size=tissue.c)
        )
        self.assertGreater(heard, 0.5)
        self.assertGreater(heard, deafened)

    def test_d_ordinary_echoes_stay_scale_invariant(self):
        quiet, loud = self._awake(), self._awake()
        rng = np.random.default_rng(22)
        for _ in range(12):
            said = rng.normal(size=32)
            quiet.receive_bridge_echo(self.bp.BridgeEcho(said, np.zeros(2)))
            loud.receive_bridge_echo(self.bp.BridgeEcho(1e3 * said, np.zeros(2)))
        np.testing.assert_allclose(loud.fast_weights(), quiet.fast_weights(), rtol=1e-9, atol=1e-15)
        np.testing.assert_allclose(
            loud.restraint_trace(), quiet.restraint_trace(), rtol=1e-9, atol=1e-15
        )

    def test_d_refusal_after_a_tiny_echo_cannot_poison_restraint(self):
        """Tiny accepted echo -> ordinary refused echo -> ordinary accepted echo, 20 seeds."""
        for seed in range(20):
            rng = np.random.default_rng(4000 + seed)
            tissue = self._awake(seed=seed)
            tissue.receive_bridge_echo(self.bp.BridgeEcho(1e-10 * rng.normal(size=32), np.zeros(2)))
            calibration = (tissue.echo_heard_energy, tissue.echo_belief_energy, tissue.heard)
            tissue.receive_bridge_echo(
                self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)), avaktavya=True
            )
            self.assertEqual(
                (tissue.echo_heard_energy, tissue.echo_belief_energy, tissue.heard),
                calibration,
                seed,
            )  # a refusal never calibrates
            energy = tissue.c * tissue.echo_belief_energy
            # What was withheld is bounded by the tissue's own echo memory, not by 1/tiny.
            self.assertLess(
                np.linalg.eigvalsh(tissue.restraint_covariance()).max() / energy,
                tissue.c / self.lt._ease(tissue.birth, self.lt.SLOW_TICKS, tissue.birth),
                seed,
            )
            before = tissue.echo_belief()
            tissue.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)))
            self.assertTrue(np.isfinite(tissue.fast_weights()).all(), seed)
            self.assertGreater(np.linalg.norm(tissue.echo_belief() - before), 0.0, seed)

    def test_d_tiny_first_echo_cannot_explode_the_next(self):
        rng = np.random.default_rng(19)
        first, second = rng.normal(size=32), rng.normal(size=32)
        tiny, plain = self._awake(), self._awake()
        tiny.receive_bridge_echo(self.bp.BridgeEcho(1e-10 * first, np.zeros(2)))
        tiny.receive_bridge_echo(self.bp.BridgeEcho(second, np.zeros(2)))
        plain.receive_bridge_echo(self.bp.BridgeEcho(first, np.zeros(2)))
        plain.receive_bridge_echo(self.bp.BridgeEcho(second, np.zeros(2)))
        self.assertLess(
            np.linalg.norm(tiny.fast_weights()), 10.0 * np.linalg.norm(plain.fast_weights())
        )
        # A sudden enormous echo after an ordinary stream moves belief smoothly, boundedly.
        for _ in range(20):
            plain.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=32), np.zeros(2)))
        before = plain.echo_belief()
        plain.receive_bridge_echo(self.bp.BridgeEcho(1e8 * rng.normal(size=32), np.zeros(2)))
        self.assertLess(np.linalg.norm(plain.echo_belief() - before), 2.0 * np.linalg.norm(before))

    # E. one coherent episode
    def test_e_ingredients_describe_one_completed_episode(self):
        rng = np.random.default_rng(17)
        tissue = self.lt.LivingTissue(2)
        for x in np.stack([_ou(rng, 300, 8, 0.3), _ou(rng, 300, 3, 0.3)], axis=1):
            tissue.observe(x, 1.0)
        expected = tissue.expectation()
        tissue.observe([2.5, -1.5], 1.0)
        expectation, discrepancy, response = tissue.emit_experience_ingredients().rows
        np.testing.assert_array_equal(expectation, expected)  # what it expected BEFORE the tick
        felt = slice(0, tissue.n)  # the input channels (a steady clock departs from nothing)
        self.assertTrue(np.all(np.abs(discrepancy[felt]) > 0.0))
        # Its response moves that same expectation toward what happened, in proportion.
        ratio = response[felt] / discrepancy[felt]
        self.assertTrue(np.all(ratio > 0.0) and np.all(ratio < 1.0), ratio)
        np.testing.assert_allclose(ratio, ratio[0], rtol=1e-9)
        with tissue.frozen():
            tissue.observe([0.1, 0.2], 1.0)
        self.assertEqual(np.abs(tissue.emit_experience_ingredients().rows[2]).max(), 0.0)


class PersistenceTests(unittest.TestCase):
    """Test 10: bit-exact reload in an isolated interpreter, nothing live touched."""

    @classmethod
    def setUpClass(cls):
        cls.lt, cls.bp = _leaf()

    def test_isolated_reload_is_bit_exact(self):
        rng = np.random.default_rng(10)
        cue, out = _switching(rng, 2500, 50)
        more = rng.normal(size=(200, 3))
        tissue = self.lt.LivingTissue(3)
        for k in range(2500):
            tissue.observe([cue[k], out[k], rng.normal()], 1.0 + 0.1 * rng.random())
        for _ in range(5):
            tissue.rest(1.0)
        tissue.emit_experience_ingredients()
        tissue.receive_bridge_echo(self.bp.BridgeEcho(rng.normal(size=40), np.zeros(2)))
        with tempfile.TemporaryDirectory() as tmp:
            saved = Path(tmp) / "tissue.npz"
            tissue.save(saved)
            np.save(Path(tmp) / "more.npy", more)
            for x in more:
                tissue.observe(x, 1.0)
            tissue.save(Path(tmp) / "expected.npz")
            script = (
                "import sys, json\n"
                f"sys.path.insert(0, {str(LEAF)!r})\n"
                "import numpy as np, living_tissue\n"
                f"t = living_tissue.LivingTissue.load({str(saved)!r})\n"
                f"for x in np.load({str(Path(tmp) / 'more.npy')!r}): t.observe(x, 1.0)\n"
                f"t.save({str(Path(tmp) / 'actual.npz')!r})\n"
                "bad = sorted(m for m in sys.modules if m.split('.')[0] in "
                "('torch', 'core', 'daemon', 'skills', 'requests', 'llama_cpp'))\n"
                "print(json.dumps(bad))\n"
            )
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
            env["CUDA_VISIBLE_DEVICES"] = ""
            done = subprocess.run(
                [sys.executable, "-I", "-B", "-c", script],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(done.stdout.strip().splitlines()[-1]), [])
            with np.load(Path(tmp) / "expected.npz") as a, np.load(Path(tmp) / "actual.npz") as b:
                self.assertEqual(sorted(a.files), sorted(b.files))
                worst = 0.0
                for key in a.files:
                    x, y = a[key], b[key]
                    self.assertEqual((x.dtype, x.shape), (y.dtype, y.shape), key)
                    if x.dtype.kind == "f":
                        np.testing.assert_array_equal(np.isnan(x), np.isnan(y), key)
                        if x.size and np.isfinite(x).any():
                            fin = np.isfinite(x)
                            worst = max(worst, float(np.max(np.abs(x[fin] - y[fin]))))
                    else:
                        np.testing.assert_array_equal(x, y, key)
                self.assertEqual(worst, 0.0)

    def test_load_refuses_a_mismatched_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.npz"
            np.savez(path, schema=np.array(-1))
            with self.assertRaises(ValueError):
                self.lt.LivingTissue.load(path)


if __name__ == "__main__":
    unittest.main()
