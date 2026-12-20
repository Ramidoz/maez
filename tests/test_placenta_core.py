"""Offline, opaque action traces. Only this fixture knows the permutation algebra."""

from itertools import permutations, product
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

PLASTIC = Path(__file__).resolve().parents[1] / "core/plastic"
with patch.object(sys, "path", [str(PLASTIC), *sys.path]):
    import placenta_core as pc


MOVES = (5, 0, 3)
PORTS = (2, 4, 1, 6)
START = ((5, 0, 3, 5, 0), (0, 5, 3, 0, 5))


def reality(h, u, changed=False):
    labels = list("kxzy")
    if u in MOVES:
        return "!"
    if not changed:
        for a in reversed(h):
            if a in MOVES:
                i = MOVES.index(a)
                labels[i], labels[i + 1] = labels[i + 1], labels[i]
    return labels[PORTS.index(u)]


def live(m, changed=False):
    prefixes = {h for n in range(4) for h in product(MOVES, repeat=n)}
    prefixes |= {h + (a,) for h in prefixes for a in range(7)}
    for h in sorted(prefixes, key=lambda h: (len(h), h)):
        for u in range(7):
            m.record_probe(h, u, reality(h, u, changed))
    return m.consolidate()


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = pc.PlacentaMind(7)
        cls.stats = live(cls.m)

    def test_rank_hinges_and_learned_identity(self):
        s = self.stats
        self.assertEqual((self.m.state_dim, self.m.anchor_count), (10, 10))
        self.assertEqual(set(self.m.discovered_test_actions), set(PORTS))
        self.assertEqual(set(self.m.hinge_pairs), {(0, 5), (0, 3)})
        self.assertEqual((s["n_tests"], s["hinge_pairs_found"]), (4, 2))
        self.assertEqual(s["identity_fallback_actions"], [])
        self.assertEqual(s["transition_ranks"], [10] * 7)
        self.assertLess(s["train_brier"], 1e-24)
        self.assertLess(s["fit_residual"], 1e-12)
        for u in PORTS:
            np.testing.assert_allclose(self.m.T[u], np.eye(10), atol=1e-12)

    def test_unseen_missions_and_long_histories_without_observation(self):
        m = self.m
        old = m.state_digest()
        between = [(3,), (0, 5), (5,), ()]
        for h0, targets in product(START, permutations("kxzy")):
            h = h0
            plan = m.plan_mission(h, targets, between)
            np.testing.assert_allclose(plan["predicted_probs"], 1, atol=1e-12)
            for u, target, steps in zip(plan["actions"], targets, between, strict=True):
                self.assertEqual(reality(h, u), target)
                self.assertEqual(m.choose_action_for_outcome(h, target)[0], u)
                h += (u,) + steps
        for u in range(7):
            h = tuple(range(7)) * 30
            p = m.predict_outcome(h, u)
            self.assertAlmostEqual(p[reality(h, u)], 1.0)
            self.assertTrue(all(0 <= x <= 1 for x in p.values()))
            self.assertAlmostEqual(sum(p.values()), 1.0)
        self.assertEqual(old, m.state_digest())

    def test_learning_surprise_and_no_record_aliases(self):
        m = pc.PlacentaMind(7)
        live(m)
        h, a = START[0], PORTS[0]
        before = m.predict_outcome(h, a)
        n = len(m.episodes)
        self.assertIsNone(m.episodes[0]["brier_surprise"])
        self.assertFalse(m.observe_step(h, a, reality(h, a))["needs_tutor"])
        for actual in (reality(h, a, True), "new"):
            r = m.observe_step(h, a, actual)
            self.assertEqual(r["predicted_dist"], before)
            self.assertAlmostEqual(r["brier_surprise"], 2)
            self.assertTrue(r["contradicted"] and r["needs_tutor"])
        r = m.record_probe(h, a, "new")
        self.assertTrue(r["contradicted"])
        self.assertEqual(r["actual_outcome"], "new")
        log = m.episodes
        self.assertEqual(
            log[-1],
            dict(
                episode_index=n + 3,
                regime_id=0,
                prefix=list(h),
                action=a,
                outcome_id="new",
                brier_surprise=r["brier_surprise"],
                contradicted=True,
            ),
        )
        log[-1]["prefix"].clear()
        log.pop()
        self.assertEqual(m.episodes[-1]["prefix"], list(h))
        self.assertEqual(m.predict_outcome(h, a), before)

    def test_new_regime_rank_one_all_constant_tests(self):
        m = pc.PlacentaMind(7)
        live(m)
        old = m.episodes
        self.assertEqual(m.begin_new_regime(), 1)
        self.assertEqual((m.state_dim, m.anchor_count, m.hinge_pairs), (0, 0, []))
        with self.assertRaises(RuntimeError):
            m.predict_outcome((), 0)
        s = live(m, True)
        self.assertEqual((s["regime_id"], s["n_anchors"], s["state_dim"]), (1, 1, 1))
        self.assertEqual(m.episodes[: len(old)], old)
        self.assertEqual(m.episodes[len(old)]["episode_index"], len(old))
        self.assertIsNone(m.episodes[len(old)]["brier_surprise"])
        self.assertEqual(m.hinge_pairs, [])
        self.assertEqual(m.discovered_test_actions, list(range(7)))
        np.testing.assert_allclose(m.T, 1)
        for a in range(7):
            self.assertAlmostEqual(m.predict_outcome(START[0], a)[reality((), a)], 1)

    def test_empirical_distributions_and_incomplete_evidence(self):
        m = pc.PlacentaMind(2)
        for h in ((), (1,)):
            for y in ("a", "b", "b"):
                m.record_probe(h, 0, y)
            m.record_probe(h, 1, "bb")
        s = m.consolidate()
        self.assertEqual(s["identity_fallback_actions"], [0])
        self.assertEqual(s["n_tests"], 2)
        self.assertAlmostEqual(m.predict_outcome((), 0)["b"], 2 / 3)
        # Each row has one minority, two majority and one certain outcome.
        self.assertAlmostEqual(s["train_brier"], (8 / 9 + 2 * (2 / 9) + 0) / 4)
        self.assertFalse(m.observe_step((), 0, "a")["contradicted"])
        self.assertTrue(m.observe_step((), 0, "unknown")["contradicted"])

    def test_partial_probes_hinge_and_rank_deficiency(self):
        m = pc.PlacentaMind(3)
        for h, y in [((), "x"), ((0,), "y"), ((0, 1, 2), "y"), ((1, 0, 2), "x")]:
            m.record_probe(h, 0, y)
        for a in (1, 2):
            m.record_probe((), a, "no")
        s = m.consolidate()
        self.assertEqual((m.discovered_test_actions, m.hinge_pairs), ([0], [(0, 1)]))
        self.assertEqual(s["identity_fallback_actions"], [1, 2])
        self.assertEqual(s["transition_ranks"], [1, 0, 0])
        self.assertAlmostEqual(m.predict_outcome((0,), 0)["y"], 1)
        self.assertFalse(np.allclose(m.T[0], np.eye(2)))

    def test_online_refinement_uses_complete_real_transition(self):
        m = pc.PlacentaMind(2)
        for h, v in [((), "a"), ((0,), "b")]:
            m.record_probe(h, 0, v)
            m.record_probe(h, 1, "c")
        m.consolidate()
        self.assertAlmostEqual(m.predict_outcome((1,), 0)["a"], 1)
        with self.assertRaises(ValueError):
            m.refine_transition((), 1)
        m.record_probe((1,), 0, "b")
        m.refine_transition((), 1)
        self.assertAlmostEqual(m.predict_outcome((1,), 0)["b"], 1)
        self.assertAlmostEqual(m.predict_outcome((0,), 0)["b"], 1)

    def test_scramble_is_reproducible_and_independent(self):
        digest = self.m.state_digest()
        c = self.m.scramble_operators(21)
        self.assertEqual(c.state_digest(), self.m.scramble_operators(21).state_digest())
        self.assertNotEqual(digest, c.state_digest())
        self.assertTrue(
            any(c.predict_outcome(h, a)[reality(h, a)] < 0.5 for h in START for a in PORTS)
        )
        c.begin_new_regime()
        self.assertEqual(self.m.state_digest(), digest)

    def test_invalid_or_unfit(self):
        m = pc.PlacentaMind(2)
        for h, a in [((2,), 0), ((), -1), ((), True)]:
            with self.assertRaises((ValueError, TypeError)):
                m.record_probe(h, a, "value")
        self.assertEqual(m.episodes, [])
        m.record_probe((1,), 0, "a")
        with self.assertRaises(ValueError):
            m.consolidate()
        with self.assertRaises(ValueError):
            self.m.plan_mission((), ["x", "y", "z"], [()])

    def test_atomic_checkpoint_with_pending_data_in_fresh_numpy_process(self):
        m = self.m.scramble_operators(seed=42)
        m.observe_step((0,), 2, "still pending")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "life.npz"
            m.save(path)
            b = pc.PlacentaMind.load(path)
            self.assertEqual(m.state_digest(), b.state_digest())
            self.assertEqual(m.episodes, b.episodes)
            for key, x in vars(m).items():
                if isinstance(x, np.ndarray):
                    self.assertEqual(x.tobytes(), vars(b)[key].tobytes())
            with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
                pc.PlacentaMind(1).save(path)
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            out = subprocess.check_output(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    """
import sys
sys.path.insert(0,sys.argv[1])
from placenta_core import PlacentaMind
m=PlacentaMind.load(sys.argv[2])
print(m.state_digest(),m.predict_outcome((0,1,5),4))
assert not {'torch','transformers','core','daemon'} & set(sys.modules)
""",
                    str(PLASTIC),
                    str(path),
                ],
                text=True,
            )
            self.assertEqual(out.strip(), f"{m.state_digest()} {m.predict_outcome((0, 1, 5), 4)}")


if __name__ == "__main__":
    unittest.main()
