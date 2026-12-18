"""CPU-only development fixtures. No locked queries or preregistration."""

import importlib
import itertools
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


class BridgeTwo(unittest.TestCase):
    def setUp(self):
        for rel in ("core/plastic/bridge_proto2.py", "scripts/experiments/bridge_proto2_eval.py"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        sys.path[:0] = [str(ROOT / "core/plastic"), str(ROOT / "scripts/experiments")]
        try:
            self.b = importlib.import_module("bridge_proto2")
            self.e = importlib.import_module("bridge_proto2_eval")
        finally:
            del sys.path[:2]
        self.rng = np.random.default_rng(137)

    def test_real_tissue_matching_even_oracle_cannot_read_one_coordinate(self):
        block = self.e.blocks(self.rng, 4)
        self.assertEqual(block.labels.shape, (4, 4))
        self.assertEqual(block.traces.shape[-2:], (3, 2))
        self.assertTrue(block.traces[..., 2, :].any())
        self.assertFalse(block.raw[..., -1].any())
        # Every unordered history, fixed lag, and single emitted coordinate matched exactly.
        for data in (block.raw, block.traces, np.sort(block.raw, axis=-1)):
            self.assertEqual(self.e.single_ceiling(data, block.labels), 0.5)
        self.assertEqual(self.e.single_ceiling(block.labels[..., None], block.labels), 1)
        for x, y in zip(block.raw, block.labels, strict=True):
            np.testing.assert_array_equal(
                np.sort(x, axis=-1), np.repeat(np.sort(x[:1], axis=-1), 4, axis=0)
            )
            delta = np.cumsum(x, axis=-1).sum(axis=-1)
            np.testing.assert_array_equal(np.sign(delta.prod(axis=-1)), y)

    def test_real_development_fit_generalizes_and_swaps_without_query_labels(self):
        fit, test = self.e.blocks(self.rng, 12), self.e.blocks(self.rng, 8)
        x = self.b.features(fit.traces)
        test_x = self.b.features(test.traces)
        pair = self.b.Pairing.fit(x, fit.labels)
        scores = pair.project(test_x)
        self.assertGreater((np.sign(scores) == test.labels).mean(), 0.5)
        self.assertGreater(np.unique(scores).size, 2)
        np.testing.assert_allclose(self.b.Pairing.fit(x, -fit.labels).project(test_x), -scores)
        np.testing.assert_array_equal(
            self.b.features(self.e.erased(test.traces)), np.zeros_like(test_x)
        )
        np.testing.assert_allclose(self.b.features(test.traces[..., ::-1, :, :]), test_x)
        self.assertRaises(ValueError, self.b.features, np.full_like(test.traces, np.nan))

    def test_noise_rank_ties_and_no_label_at_prediction(self):
        ref = np.array([1, 3, 2])
        np.testing.assert_allclose(
            self.b.noise_tail(np.array([0, -3, 1, 4]), ref), [1, 0.5, 1, 0.25]
        )
        gate = self.b.noise_tail(np.zeros(4), np.zeros(5))
        np.testing.assert_array_equal(gate, np.ones(4))

    def test_anonymous_basis_rms_and_forward_jacobian(self):
        cloud = self.rng.normal(size=(51, 14))
        basis = self.b.axes(cloud, 4)
        np.testing.assert_allclose(basis @ basis.T, np.eye(4), atol=1e-13)
        hidden = self.rng.normal(size=(4, 7))
        head = self.rng.normal(size=(4, 9))
        seen = []

        def forward(c):
            seen.append(c.copy())
            return self.e.native.BridgeEcho(c @ hidden, c @ head)

        response = self.b.babble(forward, 4, (5, 7))
        np.testing.assert_allclose(response.hidden, hidden)
        np.testing.assert_allclose(response.logits, head[:, [5, 7]])
        self.assertEqual(len(seen), 9)
        self.assertRaises(ValueError, self.b.axes, np.ones((7, 10)), 3)

    def test_local_solution_includes_distractors_and_swap(self):
        def read(c):
            return self.e.native.BridgeEcho(c, np.array([c[0], -c[0], c[1]]))

        code, info = self.b.calibrate([read], 2, (0, 1))
        self.assertGreater(info["hidden_rank"], 0)
        self.assertEqual(code.shape, (2, 2))
        self.assertTrue(np.all(np.linalg.norm(code, axis=1) <= 1 + 1e-12))
        self.assertEqual([read(row).logits.argmax() for row in code], [0, 1])
        mix = self.b.interpolate(code, np.array([-0.7, 0.2]))
        np.testing.assert_allclose(mix, self.b.interpolate(code[::-1], np.array([0.7, -0.2])))
        self.assertFalse(np.array_equal(mix[0], mix[1]))

    def test_joint_selector_can_use_orthogonal_reactions(self):
        # Two independent experiences. Both have the same scalar preference.
        # The first context links them to orthogonal hidden contrasts.
        x = np.eye(2)
        y = np.ones(2)
        examples = np.stack([x, -x], axis=1)
        unseen = np.stack([x, -x], axis=1)
        out = self.b.hidden_choices(x, y, examples, x, unseen)
        np.testing.assert_array_equal(out > 0, np.eye(2, dtype=bool))
        np.testing.assert_array_equal(
            self.b.hidden_choices(x, y, examples, x, unseen[:, ::-1]), -out
        )
        np.testing.assert_array_equal(self.b.hidden_choices(x, -y, examples, x, unseen), -out)
        np.testing.assert_array_equal(
            self.b.hidden_choices(x, y, examples, x, unseen * 0), np.zeros((2, 2))
        )

    def test_constant_hidden_reproduces_case_independent_selector(self):
        fit, test = self.e.blocks(self.rng, 12), self.e.blocks(self.rng, 8)
        x, query = self.b.features(fit.traces), self.b.features(test.traces)
        # As in B, contexts are independent of experience and each held
        # phrasing has just one fixed contrast shared by all queries.
        directions = np.array([[1.0, 0.0], [1.0, 1.0]])
        phrases = np.stack([directions, -directions], axis=1)
        support = phrases[self.rng.integers(len(phrases), size=fit.labels.size)]
        args = (x, fit.labels, support, query, phrases)
        observed = self.b.hidden_choices(*args)
        constant = self.b.hidden_choices(*args, constant_hidden=True)
        # The control must retain the tissue-only cross-moment even when
        # the original hidden pairs would cancel to zero.
        axis = x.reshape(fit.labels.size, -1).T @ fit.labels.ravel() / fit.labels.size
        expected = np.broadcast_to(query @ axis, observed.shape)
        np.testing.assert_allclose(constant, expected)
        np.testing.assert_allclose(
            self.b.hidden_choices(
                x, fit.labels, support * 0, query, phrases * 0, constant_hidden=True
            ),
            expected,
        )
        np.testing.assert_array_equal(np.sign(constant), np.sign(observed))
        self.assertTrue(np.all(np.sign(observed) == test.labels))
        trials = {
            key: (np.stack([scores, -scores], axis=1), None)
            for key, scores in (("intact", observed), ("constant_hidden", constant))
        }
        result = self.e.adjudicate(trials, test.labels, (0, 1), self.e.null_swaps(self.rng, 8), 0)
        self.assertFalse(result["passed"]["selector"])

    def test_unsteered_completion_likelihoods(self):
        with self.e.native.NativeBridge("4b") as model:
            examples = (("Dev only\n", "One.", "Two."),)
            states, log_scores = self.e.candidate_hidden(model, examples)
            self.assertEqual(states.shape, (1, 2, model.width))
            self.assertTrue(np.all(np.isfinite(log_scores)))
            self.assertTrue(np.all(np.array(log_scores) < 0))
            self.assertFalse(np.array_equal(states[0, 0], states[0, 1]))

    def test_selector_reacts_to_hidden_not_candidate_index(self):
        a = np.array([[1.0, 3.0, 4.0], [1.0, -1.0, 4.0]])
        test = np.stack([a, a[::-1], np.ones_like(a)])
        margin = self.b.resonance(np.stack([a, a]), test)
        self.assertGreater(margin[0], 0)
        self.assertEqual(margin[0], -margin[1])
        self.assertEqual(margin[2], 0)

    def test_exact_swap_clusters_four_cases_phrasings_and_maps(self):
        y = np.tile([1, -1, -1, 1], (5, 1))
        signed = np.stack([y, -y])
        odds = np.stack([signed, signed])
        tokens = np.where(odds > 0, 5, 7)
        a = self.e.summarize(odds, tokens, y, (5, 7))
        self.assertEqual(a["forced"]["p"], 1 / 32)
        self.assertEqual(a["greedy"]["p"], 1 / 32)
        self.assertEqual(a["forced"]["accuracy"], 1)
        wrong = self.e.summarize(odds * 0, tokens * 0, y, (5, 7))
        self.assertEqual(wrong["forced"]["accuracy"], 0.5)
        self.assertEqual(wrong["greedy"]["accuracy"], 0)
        self.assertEqual(wrong["greedy"]["p"], 1)
        random = self.rng.integers(-1, 2, size=odds.shape)
        per = (random * signed).sum(axis=(0, 1, 3))
        exact = np.mean([s @ per >= per.sum() for s in itertools.product([-1, 1], repeat=len(y))])
        self.assertEqual(self.e.summarize(random, None, y, (5, 7))["selector"]["p"], exact)

    def test_gate_requires_every_control_and_no_false_confidence(self):
        passed = dict(accuracy=0.8, p=0.0001, by_map=[0.75, 0.85], by_query=[0.85, 0.75])
        self.assertTrue(self.e.passes(passed, [0.6, 0.61], 0))
        self.assertFalse(self.e.passes(passed, [0.8, 0.61], 0))
        self.assertFalse(self.e.passes(passed, [0.6], 1))
        self.assertFalse(self.e.passes(dict(passed, by_map=[0.5, 1]), [0.6], 0))
        self.assertFalse(self.e.passes(dict(passed, p=1), [0.6], 0))

    def test_registration_rejects_tampering_and_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = {"unit": "dev", "seed": 123}
            path = self.e.register(Path(tmp), plan)
            self.assertEqual(self.e.check_lock(path, plan), self.e.digest(path))
            self.assertRaises(ValueError, self.e.check_lock, path, {"seed": 124})
            self.assertRaises(FileExistsError, self.e.register, Path(tmp), plan)
            path.write_text(json.dumps(dict(plan, seed=9)))
            self.assertRaises(ValueError, self.e.check_lock, path, plan)

    def test_calibration_tries_to_defeat_other_vocabulary_tokens(self):
        def read(c):
            return self.e.native.BridgeEcho(c, np.array([c[0], -c[0], 0.5]))

        code, _ = self.b.calibrate([read], 2, (0, 1))
        self.assertEqual([read(row).logits.argmax() for row in code], [0, 1])

    def test_choice_calibration_prefers_a_win_to_high_probability_miss(self):
        # A draw with a strong distractor is still a miss.
        values = np.array([[[4, 5, 0, 0]], [[3, 2.9, 2.9, 2.9]]], dtype=float)
        gap = self.b.margins(values, (0, 1))
        self.assertLess(gap[0, 0, 0], 0)
        self.assertGreater(gap[1, 0, 0], 0)

    def test_common_distractor_cannot_collapse_supported_endpoints(self):
        # Both symbols lose to an unrelated token. Their best ranks coincide
        # at the origin, yet an actual log-odds channel exists.
        def read(c):
            x = c[0]
            return self.e.native.BridgeEcho(c, np.array([x, -x, 3 + 3 * abs(x)]))

        code, _ = self.b.calibrate([read], 2, (0, 1))
        self.assertGreater(code[0, 0], code[1, 0])

    def test_query_uses_no_target_or_support_order(self):
        rows = []

        def read(c):
            rows.append(c.copy())
            return self.e.native.BridgeEcho(c, np.r_[c, -c, 0])

        strength = np.array([[0.45, -0.2, 0.1, -0.6]])
        odds, tokens = self.e.choices([read], np.array([[1.0], [-1.0]]), strength, (0, 1))
        self.assertEqual(len(rows), strength.size * 2)
        np.testing.assert_allclose(odds[0, 0], 2 * strength)
        np.testing.assert_array_equal(tokens[0, 1], 1 - tokens[0, 0])

    def test_runner_negative_controls_and_double_blind_shuffles(self):
        y = np.tile([1, -1, -1, 1], (12, 1))
        shuffled = self.e.shuffled(self.rng, y)
        self.assertGreater(len(shuffled), 1)
        for alt in shuffled.values():
            self.assertFalse(np.array_equal(alt, y))
            self.assertFalse(np.array_equal(alt, -y))
            np.testing.assert_array_equal(alt.sum(axis=1), 0)
        signed = np.stack([y, -y])
        trials = {
            "intact": np.stack([signed, signed]),
            "noise": np.zeros((2, *signed.shape)),
            "erased": np.zeros((2, *signed.shape)),
            "shuffle": -np.stack([signed, signed]),
        }
        results = {k: (v, None) for k, v in trials.items()}
        flips = self.e.null_swaps(self.rng, len(y))
        with self.assertRaisesRegex(ValueError, "constant_hidden"):
            self.e.adjudicate(results, y, (0, 1), flips, 0)
        results["constant_hidden"] = results["noise"]
        report = self.e.adjudicate(results, y, (0, 1), flips, 0)
        self.assertTrue(report["passed"]["selector"])
        self.assertEqual(len(report["null_scores"]["selector"]), self.e.SHUFFLES)
        results["shuffle"] = results["intact"]
        self.assertFalse(self.e.adjudicate(results, y, (0, 1), flips, 0)["passed"]["selector"])

    def test_inference_locked_and_sequential(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertRaises(ValueError, self.e.prerequisite, Path(tmp), "27b", "dev")
            self.assertIsNone(self.e.prerequisite(Path(tmp), "4b", "dev"))
        self.assertTrue(set(self.e.TRAIN).isdisjoint(self.e.HELD))

    def test_no_spoken_choice_for_refused_queries(self):
        scores = np.ones((1, 2, 1, 2))
        refuse = np.array([[False, True]])
        self.assertEqual(self.e.release(scores, None, refuse)[0][0][0], [0, None])
        self.assertEqual(
            self.e.release(scores, np.full(scores.shape, 43), refuse)[0][1][0], [43, None]
        )
        self.assertIsNone(self.e.release(scores * 0, None, refuse)[0][0][0][0])

    def test_protocol_registration_time_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.e.register(Path(tmp), {"seed": "dev"})
            self.assertIn("registered_utc", json.loads(path.read_bytes()))

    def test_experiment_registration_binds_both_ggufs_source_and_test(self):
        models = {"4b": "dev-small", "27b": "dev-large"}
        plan = self.e.protocol(models)
        self.assertEqual(set(plan["models"]), {"4b", "27b"})
        self.assertIn(Path(__file__).name, plan["sources"])
        self.assertEqual(len(set(plan["seeds"].values())), 2)
        self.assertIn("living_tissue.py", plan["sources"])
        self.assertEqual(self.e.protocol(models), plan)

    def test_forecast_refuses_erasure_without_access_to_futures(self):
        fit = self.e.blocks(self.rng, 8)
        query = self.e.blocks(self.rng, 3)
        nuisance = self.e.blocks(self.rng, 3, noise=True)
        x = self.b.features(fit.traces)
        ref = self.b.features(nuisance.traces).reshape(-1, x.shape[-1])
        args = [x, fit.labels, {}, query.traces, nuisance.traces, ref]
        scores, confidence = self.e.forecast(*args)
        self.assertEqual(confidence["erased"]["expressed"], 0)
        np.testing.assert_array_equal(scores["erased"], np.zeros_like(scores["erased"]))
        query.labels *= -1
        self.assertEqual(self.e.forecast(*args)[1], confidence)
        self.assertEqual(self.e.forecast(*args)[0]["intact"].tolist(), scores["intact"].tolist())

    def test_native_last_token_cache_and_coherence_dev_only(self):
        with self.e.native.NativeBridge("4b") as m:
            prompt = "Fixture only:"
            ids = m.tokenize(prompt)
            residual = self.e.middle(m, ids)
            self.assertEqual(residual.shape, (len(ids), m.width))
            self.assertTrue(np.isfinite(residual).all())
            expected = m.probe(prompt)
            for route in ["embd", "cvec"]:
                basis = self.b.axes(m.token_rows(np.arange(10)), 2)
                read = self.e.Poke(m, prompt, route, basis)
                clear = read(np.zeros(2))
                self.assertEqual(expected.logits.argmax(), clear.logits.argmax())
                actual = read(np.array([0.2, 0.1]))
                self.assertFalse(np.array_equal(clear.hidden, actual.hidden))
                np.testing.assert_array_equal(clear.logits, read(np.zeros(2)).logits)
                sample = self.e.continuation(read, np.zeros(2), " fine.", 3)
                self.assertGreaterEqual(sample["perplexity"], 1)
                self.assertTrue(sample["text"])
            np.testing.assert_array_equal(expected.logits, m.probe(prompt).logits)
            self.assertNotIn("libggml-cuda", Path("/proc/self/maps").read_text())


if __name__ == "__main__":
    unittest.main()
