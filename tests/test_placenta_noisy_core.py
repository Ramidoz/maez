"""One continuous stochastic stream. Only this simulator knows the physics."""

from copy import deepcopy
from fractions import Fraction
from itertools import permutations, product
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

PLASTIC = Path(__file__).resolve().parents[1] / "core/plastic"
with patch.object(sys, "path", [str(PLASTIC), *sys.path]):
    import placenta_noisy_core as pc

MOVES = (4, 1)
PENS = (2, 0, 3)
LABELS = ("z", "f", "k")
ACTIONS = range(len(MOVES) + len(PENS))
SLIP, JUMP = 0.03, 0.04
STATES = tuple(permutations(LABELS))


def rotate(row, offset):
    return tuple(LABELS[(LABELS.index(x) + offset) % len(LABELS)] for x in row)


def move(row, action):
    if action not in MOVES:
        return row
    i = MOVES.index(action)
    # row maps a held descriptor to its current name. Exchange the two
    # names wherever they are, never the two descriptor indices.
    a, b = LABELS[i : i + 2]
    return tuple({a: b, b: a}.get(dest, dest) for dest in row)


class Life:
    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.row = LABELS
        self.reopen = False
        self.jumps = self.slips = 0

    def step(self, a):
        if self.rng.random() < JUMP:
            self.row = rotate(self.row, self.rng.choice((-1, 1)))
            self.jumps += 1
        self.row = move(self.row, a)
        y = "*"
        if a in PENS:
            pen = PENS.index(a)
            if self.rng.random() < SLIP:
                pen = (pen + self.rng.choice((-1, 1))) % len(PENS)
                self.slips += 1
            y = (LABELS if self.reopen else self.row)[pen]
        return y

    def live(self, mind, ticks):
        for _ in range(ticks):
            a = self.rng.choice(ACTIONS)
            mind.record_step(a, self.step(a), action_prob=1 / len(ACTIONS))

    def diagnostic(self, mind):
        u = self.rng.choice(ACTIONS)
        outcomes = []
        for a in (u, mind.diagnostic_action, u):
            y = self.step(a)
            mind.record_step(a, y)
            outcomes.append(y)
        return mind.record_invariant_trial(u, outcomes[0], outcomes[-1])


def oracle_kernel():
    # Physical law available to the referee only, independent of learned operators.
    kernel = np.zeros((len(ACTIONS), len(LABELS) + 1, len(STATES), len(STATES)))
    for a, (s, row) in product(ACTIONS, enumerate(STATES)):
        emission = np.zeros(len(LABELS) + 1)
        if a in MOVES:
            emission[-1] = 1
        else:
            emission[:-1] = SLIP / (len(PENS) - 1)
            emission[LABELS.index(row[PENS.index(a)])] = 1 - SLIP
        for d, p in ((0, 1 - JUMP), (-1, JUMP / 2), (1, JUMP / 2)):
            kernel[a, :, s, STATES.index(rotate(move(row, a), d))] += p * emission
    return kernel


def oracle_loss(steps):
    kernel = oracle_kernel()
    b = np.full(len(STATES), 1 / len(STATES))
    losses = []
    for e in steps:
        b = b @ kernel[e["action"], (*LABELS, "*").index(e["outcome_id"])]
        losses.append(-math.log(b.sum()))
        b /= b.sum()
    return np.mean(losses[len(losses) * 4 // 5 :])


def reference_plan(m, goals, left, b):
    if not goals:
        return 1.0
    if left < len(goals):
        return 0.0
    values = []
    for mat in m.O:
        value = 0.0
        for y, mass in zip(m.outcome_ids, b @ mat, strict=True):
            p = mass.sum()
            if p:
                value += p * reference_plan(m, goals[int(y == goals[0]) :], left - 1, mass / p)
        values.append(value)
    return max(values)


def reference_sensing(m, goals, probes, announced, delivery):
    """Enumerate normalized posteriors, weighting each branch by its probability."""
    operators = m.O

    def scores(b, left):
        result = []
        for action in operators:
            total = 0.0
            for kernel in action:
                branch = b @ kernel
                p = branch.sum()
                if not p:
                    continue
                posterior = branch / p
                if left > 1:
                    continuation = max(scores(posterior, left - 1))
                else:
                    for a in announced:
                        posterior = sum(posterior @ obs for obs in operators[a])
                    continuation = reference_plan(m, goals, delivery, posterior)
                total += p * continuation
            result.append(total)
        return result

    return scores(m.belief, probes)


def jeffreys(seq):
    prob = Fraction(1)
    for i, bit in enumerate(seq):
        prob *= Fraction(2 * seq[:i].count(bit) + 1, 2 * (i + 1))
    return prob


def exact_e(seq):
    n = len(seq)
    mix = jeffreys(seq) / n
    for i in range(1, n):
        mix += jeffreys(seq[:i]) * jeffreys(seq[i:]) / (i * (i + 1))
    p = Fraction(sum(seq), n)
    return mix / (p ** sum(seq) * (1 - p) ** (n - sum(seq)))


class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = pc.NoisyPlacentaMind(len(ACTIONS))
        cls.life = Life(17)
        cls.life.live(cls.m, 3600)
        start = time.perf_counter()
        cls.stats = cls.m.consolidate()
        cls.seconds = time.perf_counter() - start

    def test_unlabelled_model_order_and_oracle_gap(self):
        m, s = self.m, self.stats
        self.assertGreater(self.life.slips, 0)
        self.assertGreater(self.life.jumps, 0)
        self.assertEqual(m.state_dim, 6, s)
        self.assertEqual(s["state_dim"], m.state_dim)
        self.assertEqual(set(s["candidate_scores"]), set(range(1, 9)))
        self.assertEqual(min(s["candidate_scores"], key=s["candidate_scores"].get), m.state_dim)
        self.assertEqual(m.outcome_ids, sorted((*LABELS, "*")))
        self.assertIn(m.diagnostic_action, MOVES)
        self.assertEqual(s["diagnostic_action"], m.diagnostic_action)
        self.assertLess(s["heldout_log_loss"], oracle_loss(m.episodes) + 0.06)
        self.assertEqual(m.O.shape, (5, 4, 6, 6))
        self.assertTrue((m.O >= 0).all())
        np.testing.assert_allclose(m.O.sum(axis=(1, 3)), 1.0, atol=1e-14)
        obs = m.episodes
        windows = [
            i
            for i in range(1, len(obs) - 1)
            if obs[i - 1]["action"] == obs[i + 1]["action"]
            and obs[i]["action"] == m.diagnostic_action
        ]
        rate = (1 + sum(obs[i - 1]["outcome_id"] != obs[i + 1]["outcome_id"] for i in windows)) / (
            len(windows) + 2
        )
        self.assertEqual(s["v_change_rate"], rate)

    def test_single_stream_posterior_and_predict_before_update(self):
        m = deepcopy(self.m)
        b = np.full(m.state_dim, 1 / m.state_dim)
        O = m.O
        for e in m.episodes:
            b = b @ O[e["action"], m.outcome_ids.index(e["outcome_id"])]
            b /= b.sum()
        np.testing.assert_allclose(m.belief, b, atol=1e-14)
        before = m.predict_outcome(0)
        expected = m.belief @ O[0, m.outcome_ids.index("k")]
        r = m.record_step(0, "k", action_prob=0.75)
        self.assertEqual(r["predicted_dist"], before)
        self.assertAlmostEqual(r["log_loss"], -math.log(before["k"]))
        np.testing.assert_allclose(m.belief, expected / expected.sum())
        self.assertAlmostEqual(r["belief_entropy"], -sum(x * math.log(x) for x in m.belief if x))
        self.assertEqual(
            m.episodes[-1],
            dict(
                tick_index=3600,
                regime_id=0,
                action=0,
                outcome_id="k",
                action_prob=0.75,
                log_loss=r["log_loss"],
            ),
        )
        self.assertEqual(m.record_step(0, "brand-new")["log_loss"], -math.log(1e-12))
        np.testing.assert_allclose(m.belief, 1 / m.state_dim)
        self.assertAlmostEqual(sum(m.predict_outcome(2, belief=b).values()), 1.0)
        m.O.fill(0)
        m.belief.fill(0)
        self.assertAlmostEqual(m.belief.sum(), 1.0)
        self.assertGreater(m.O.sum(), 0)

    def test_relocalization_from_real_observations_after_rotation(self):
        m = deepcopy(self.m)
        row = self.life.row
        for a, y in zip(PENS, row, strict=True):
            m.record_step(a, y)
        shifted = rotate(row, 1)
        old = m.predict_outcome(PENS[-1])[shifted[-1]]
        for a, y in zip(PENS[:-1], shifted[:-1], strict=True):
            m.record_step(a, y)
        dist = m.predict_outcome(PENS[-1])
        self.assertEqual(max(dist, key=dist.get), shifted[-1])
        self.assertGreater(dist[shifted[-1]], old)

    def test_exact_mission_value_and_greedy_policy(self):
        m = self.m
        before = m.state_digest()
        goals = LABELS[:2]
        active = m.choose_mission_action(goals, 4)
        self.assertAlmostEqual(active["expected_value"], reference_plan(m, goals, 4, m.belief))
        greedy = m.choose_mission_action(goals, 4, allow_active_sensing=False)
        self.assertEqual(
            greedy["action"], max(ACTIONS, key=lambda a: m.predict_outcome(a)[goals[0]])
        )
        self.assertFalse(greedy["is_probe"])
        self.assertEqual(active["is_probe"], active["action"] != greedy["action"])
        self.assertEqual(m.state_digest(), before)

    def test_sensing_on_learned_operators_including_random_referee(self):
        m = self.m
        before = m.state_digest()
        args = (LABELS[:2], 1, (*MOVES, MOVES[0]), 2)
        scores = reference_sensing(m, *args)
        best = m.choose_sensing_action(*args)
        self.assertTrue(best["is_probe"])
        self.assertEqual(best["action"], int(np.argmax(scores)))
        self.assertAlmostEqual(best["expected_value"], max(scores), delta=1e-14)
        for rng in (random.Random(48), np.random.default_rng(42)):
            other = deepcopy(rng)
            for _ in range(10):
                pick = m.choose_sensing_action(*args, random_probe_rng=rng)
                a = int(other.choice(ACTIONS))
                self.assertEqual(pick["action"], a)
                self.assertTrue(pick["is_probe"])
                self.assertAlmostEqual(pick["expected_value"], scores[a], delta=1e-14)
        self.assertEqual(m.state_digest(), before)

    def test_paired_two_attempt_recovery_after_outside_rotations(self):
        # Real filtered beliefs only. An independent referee integrates both
        # attempts over all slips and further rotations, including first misses.
        m, life = deepcopy(self.m), deepcopy(self.life)
        kernel = oracle_kernel()
        total = np.zeros(2)
        probes = 0

        def success(a, physical, target):
            branches = physical @ kernel[a]
            result = branches[target].sum()
            for i, label in enumerate((*LABELS, "*")):
                if i == target or not branches[i].sum():
                    continue
                mass = m.belief @ m.O[a, m.outcome_ids.index(label)]
                next_a = max(
                    ACTIONS, key=lambda u: m.predict_outcome(u, belief=mass)[LABELS[target]]
                )
                result += (branches[i] @ kernel[next_a, target]).sum()
            return result

        for _ in range(240):
            life.live(m, 10)
            life.row = rotate(life.row, life.rng.choice((-1, 1)))
            # The hidden jump is not supplied to either policy. The next
            # step is also exposed to the ordinary outside process.
            physical = np.zeros(len(STATES))
            for d, p in ((0, 1 - JUMP), (-1, JUMP / 2), (1, JUMP / 2)):
                physical[STATES.index(rotate(life.row, d))] = p
            for i, x in enumerate(LABELS):
                active = m.choose_mission_action([x], 2)
                greedy = m.choose_mission_action([x], 2, allow_active_sensing=False)
                if active["is_probe"]:
                    if not probes:
                        for rng in (random.Random(42), np.random.default_rng(5)):
                            alt = m.choose_mission_action([x], 2, random_probe_rng=rng)
                            self.assertIn(alt["action"], ACTIONS)
                            self.assertTrue(alt["is_probe"])
                    probes += 1
                total[0] += success(active["action"], physical, i)
                total[1] += success(greedy["action"], physical, i)
        self.assertGreater(probes, 0)
        self.assertGreater(total[0], total[1])

    def test_continuous_diagnostics_law_break_and_new_regime(self):
        m = deepcopy(self.m)
        life = deepcopy(self.life)
        jumps = life.jumps
        for n in range(1, 257):
            trial = life.diagnostic(m)
            self.assertEqual(trial["trial_count"], n)
            self.assertFalse(trial["law_broken"])
        self.assertGreater(life.jumps, jumps)
        life.reopen = True
        for _ in range(128):
            trial = life.diagnostic(m)
            if trial["needs_tutor"]:
                break
        self.assertTrue(trial["law_broken"], trial)
        self.assertGreaterEqual(trial["e_value"], 100)
        old = m.episodes
        self.assertEqual(m.begin_new_regime(), 1)
        self.assertEqual(m.state_dim, 0)
        self.assertIsNone(m.diagnostic_action)
        life.live(m, 1200)
        result = m.consolidate()
        self.assertEqual(result["state_dim"], 1, result)
        self.assertEqual(m.episodes[: len(old)], old)
        self.assertEqual(m.episodes[-1]["regime_id"], 1)
        self.assertEqual(life.diagnostic(m)["trial_count"], 1)
        self.roundtrip(m)

    def roundtrip(self, m):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "one.ghost"
            m.save(path)
            saved = path.read_bytes()
            with patch.object(pc.os, "replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    m.save(path)
            self.assertEqual(path.read_bytes(), saved)
            self.assertEqual(list(Path(folder).iterdir()), [path])
            with np.load(path, allow_pickle=False) as data:
                for key in data.files:
                    self.assertFalse(data[key].dtype.hasobject)
            loaded = pc.NoisyPlacentaMind.load(path)
            self.assertEqual(loaded.state_digest(), m.state_digest())
            np.testing.assert_array_equal(m.O, loaded.O)
            np.testing.assert_array_equal(m.belief, loaded.belief)
            self.assertEqual(
                m.record_invariant_trial(1, "x", "y"), loaded.record_invariant_trial(1, "x", "y")
            )
            self.assertEqual(m.record_step(0, "x"), loaded.record_step(0, "x"))
            self.assertEqual(loaded.state_digest(), m.state_digest())
            code = """import sys
sys.path.insert(0,sys.argv[1])
from placenta_noisy_core import NoisyPlacentaMind
print(NoisyPlacentaMind.load(sys.argv[2]).state_digest())
assert not {'torch','transformers','core','daemon'} & set(sys.modules)
"""
            self.assertEqual(
                subprocess.check_output(
                    [sys.executable, "-I", "-B", "-c", code, str(PLASTIC), str(path)], text=True
                ).strip(),
                pc.NoisyPlacentaMind.load(path).state_digest(),
            )

    def test_atomic_resume_with_pending_data(self):
        m = deepcopy(self.m)
        for bit in (0, 0, 1, 0, 1):
            m.record_invariant_trial(1, "p", str(bit) if bit else "p")
        m.record_step(0, "x")
        self.roundtrip(m)


class ContractTests(unittest.TestCase):
    def test_sensing_matches_independent_brute_force(self):
        # Dense noisy kernels, including informative outcomes during forced
        # actions. Those outcomes must be marginalized, never used to branch.
        m = pc.NoisyPlacentaMind(2)
        rng = np.random.default_rng(901)
        raw = rng.random((2, 2, 3, 3))
        m._O = raw / raw.sum((1, 3), keepdims=True)
        m._belief = np.array([0.2, 0.5, 0.3])
        m._outcomes = ["x", "y"]
        for args in (
            (["x", "y"], 3, [1, 0, 0], 2),
            (["x", "y"], 3, [0, 0, 1], 2),
            (["x"], 3, [1, 0], 2),
            (["y", "y"], 2, [], 3),
            (["y"], 1, [0, 1], 1),
        ):
            with self.subTest(args=args):
                scores = reference_sensing(m, *args)
                pick = m.choose_sensing_action(*args)
                self.assertEqual(pick["action"], int(np.argmax(scores)))
                self.assertAlmostEqual(pick["expected_value"], max(scores), delta=1e-14)
        post = sum(m.belief @ kernel for kernel in m.O[1])
        base = m.choose_sensing_action(["x", "y"], 0, [1], 2)
        expected = reference_plan(m, ["x", "y"], 2, post)
        self.assertAlmostEqual(base["expected_value"], expected, delta=1e-14)

    def test_no_delivery_credit_during_probes_or_announced_actions(self):
        m = pc.NoisyPlacentaMind(1)
        with self.assertRaises(ValueError):
            m.choose_sensing_action(["x"], 1, [], 1)
        for symbol in "xy" * 20:
            m.record_step(0, symbol)
        m.consolidate(max_states=1)
        expected = m.predict_outcome(0)["x"] ** 2
        pick = m.choose_sensing_action(["x", "x"], 3, [0], 2)
        self.assertAlmostEqual(pick["expected_value"], expected, delta=1e-14)
        for goals in (["x", "x"], ["unseen"]):
            self.assertEqual(m.choose_sensing_action(goals, 1, [], 1)["expected_value"], 0.0)
        for args in (([], 1, [], 1), (["x"], -1, [], 1), (["x"], 1, [], 0), (["x"], 1, [1], 1)):
            with self.assertRaises(ValueError):
                m.choose_sensing_action(*args)

    def test_spurious_extra_states_cost_more_than_tiny_validation_gains(self):
        # Two independent regression streams where a near-duplicate state
        # initially won by less than a nat across the entire validation tail.
        for seed, changed in ((0, False), (10, True)):
            life = Life(seed)
            m = pc.NoisyPlacentaMind(len(ACTIONS))
            life.live(m, 3600)
            if changed:
                life.reopen = True
                m.begin_new_regime()
                life.live(m, 1200)
            with self.subTest(seed=seed):
                result = m.consolidate()
                self.assertEqual(result["state_dim"], 1 if changed else len(STATES), result)

    def test_scaled_tree_has_exact_forward_backward_expected_counts(self):
        # Include odd and even sizes so no terminal observation can disappear.
        rng = np.random.default_rng(98)
        for n in (1, 2, 7, 15, 20):
            matrices = rng.uniform(size=(n, 3, 3))
            expected = []
            for i, mat in enumerate(matrices):
                left = right = np.ones(3)
                for other in matrices[:i]:
                    left = left @ other
                for other in matrices[i + 1 :][::-1]:
                    right = other @ right
                joint = mat * np.outer(left, right)
                expected.append(joint / joint.sum())
            np.testing.assert_allclose(pc._sufficient_counts(matrices), expected, atol=1e-14)

    def test_fixture_exchanges_names_after_a_rotation(self):
        self.assertEqual(move(("k", "z", "f"), MOVES[0]), ("k", "f", "z"))

    def test_cold_validation_and_immutability(self):
        m = pc.NoisyPlacentaMind(2)
        self.assertEqual((m.regime_id, m.n_actions, m.alpha_law), (0, 2, 0.01))
        self.assertEqual(
            m.record_step(0, "abc"), dict(predicted_dist=None, log_loss=None, belief_entropy=None)
        )
        for a, o in ((True, "a"), (-1, "a"), (2, "a"), (0, None)):
            with self.assertRaises((ValueError, TypeError)):
                m.record_step(a, o)
        with self.assertRaises(ValueError):
            m.record_step(1, "b", action_prob=0.0)
        m.episodes[0]["action"] = 7
        self.assertEqual([e["action"] for e in m.episodes], [0])
        for alpha in (0, 1, float("nan")):
            with self.assertRaises(ValueError):
                pc.NoisyPlacentaMind(2, alpha_law=alpha)
        with self.assertRaises(ValueError):
            pc.NoisyPlacentaMind(0)

    def test_exact_jeffreys_mixture_against_rationals_including_endpoints(self):
        for bits in product((0, 1), repeat=6):
            m = pc.NoisyPlacentaMind(2, alpha_law=0.25)
            for i, bit in enumerate(bits, 1):
                result = m.record_invariant_trial(0, "a", "b" if bit else "a")
                self.assertEqual(result["y"], bit)
                self.assertAlmostEqual(result["e_value"], float(exact_e(bits[:i])), places=13)
                self.assertEqual(result["law_broken"], result["e_value"] >= 4)
            m.reset_invariant_monitor()
            self.assertEqual(m.record_invariant_trial(1, "a", "a")["trial_count"], 1)

    def test_unobserved_middle_action_cannot_win_on_prior_alone(self):
        m = pc.NoisyPlacentaMind(2)
        for _ in range(20):
            m.record_step(1, "same")
        self.assertEqual(m.consolidate(max_states=1)["diagnostic_action"], 1)

    def test_arbitrary_alphabet_and_chronological_validation(self):
        m = pc.NoisyPlacentaMind(2)
        for a in range(100):
            m.record_step(a % 2, str(a % 2))
        for a in range(25):
            m.record_step(a % 2, "future")
        stats = m.consolidate(max_states=2)
        self.assertGreater(stats["heldout_log_loss"], math.log(2))
        self.assertEqual(m.outcome_ids, ["0", "1", "future"])
        self.assertTrue(np.isfinite(m.O).all())
        self.assertEqual(m.choose_mission_action(["missing"], 1)["expected_value"], 0.0)
        self.assertEqual(m.choose_mission_action(["0", "1"], 1)["expected_value"], 0.0)
        with self.assertRaises(ValueError):
            m.choose_mission_action([], 1)
        with self.assertRaises(ValueError):
            m.choose_mission_action(["0"], 0)
